"""River-style SQL formatter implementing https://www.sqlstyle.guide layout rules.

Parses SQL with sqlglot, then re-renders it so that root keywords are
right-aligned against a common character boundary (the "river"), with
implementation detail left-aligned on the other side.

Layout rules encoded here (from the guide):

* Root keywords (SELECT, FROM, WHERE, GROUP BY, ...) right-align so they all
  end on the same character boundary.
* Reserved keywords are uppercased (delegated to sqlglot's generator).
* ``AS`` is always emitted for aliases (sqlglot default).
* Newline before every AND / OR, right-aligned into the river.
* Qualified joins (INNER/LEFT/...) are indented to the right of the river,
  with ON underneath and extra conditions indented three further spaces.
  Bare ``JOIN`` is the exception and sits before the river with ``ON``
  right-aligned.
* Subqueries are laid out to the right of the river using the same style
  recursively, opening parenthesis hugging the sub-SELECT.
* UPDATE / DELETE / INSERT follow the guide's examples.

Safety: after formatting, the output is re-parsed and compared against the
input's canonical sqlglot rendering. If the formatter would change the
meaning of a query (or hits an unsupported construct), it falls back to
sqlglot's own pretty printer instead of emitting anything semantically
different.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

__all__ = ["RiverFormatter", "format_sql", "UnsupportedSyntax"]

MIN_RIVER = len("SELECT")  # 6 — the guide's examples never go narrower


class UnsupportedSyntax(Exception):
    """Raised internally when a construct has no river layout implemented."""


# Select args this formatter knows how to lay out. Anything else present and
# truthy triggers the sqlglot-pretty fallback rather than silently dropping a
# clause. Both spellings of from/with are listed: sqlglot 30 renamed the arg
# keys "from" -> "from_" and "with" -> "with_".
_KNOWN_SELECT_ARGS = {
    "expressions",
    "from",
    "from_",
    "joins",
    "where",
    "group",
    "having",
    "qualify",
    "order",
    "limit",
    "offset",
    "with",
    "with_",
    "distinct",
}

_CMP_OPS = {
    exp.EQ: "=",
    exp.NEQ: "<>",
    exp.GT: ">",
    exp.GTE: ">=",
    exp.LT: "<",
    exp.LTE: "<=",
}


def _unwrap(node: exp.Expression) -> exp.Expression:
    """Strip Subquery/Paren wrappers down to the underlying query."""
    while isinstance(node, (exp.Subquery, exp.Paren)):
        node = node.this
    return node


@dataclass
class RiverFormatter:
    dialect: str | None = None
    max_line: int = 78          # soft budget for inline lists before wrapping
    semicolon: bool = True      # terminate statements with ';'
    fallback: bool = True       # fall back to sqlglot pretty on failure
    _warnings: list = field(default_factory=list, repr=False)

    # ------------------------------------------------------------------ API

    def format(self, sql: str) -> str:
        self._warnings = []
        statements = [s for s in sqlglot.parse(sql, read=self.dialect) if s is not None]
        rendered = [self._format_statement(s) for s in statements]
        joined = "\n\n".join(rendered)
        return joined + ("\n" if not joined.endswith("\n") else "")

    @property
    def warnings(self) -> list[str]:
        return list(self._warnings)

    # ----------------------------------------------------------- statements

    def _format_statement(self, node: exp.Expression) -> str:
        try:
            lines = self._render_statement(node, 0)
            text = "\n".join(lines).rstrip()
            self._verify(node, text)
        except UnsupportedSyntax as e:
            if not self.fallback:
                raise
            self._warnings.append(f"fell back to sqlglot pretty: {e}")
            text = node.sql(dialect=self.dialect, pretty=True)
        if self.semicolon:
            text += ";"
        return text

    def _verify(self, original: exp.Expression, formatted: str) -> None:
        """Ensure the formatted text parses back to the same query."""
        try:
            reparsed = sqlglot.parse_one(formatted, read=self.dialect)
        except Exception as e:  # pragma: no cover - defensive
            raise UnsupportedSyntax(f"output failed to re-parse: {e}") from e
        # normalize_functions on both sides: we intentionally uppercase
        # function names, which some dialects (e.g. BigQuery) would otherwise
        # preserve verbatim and flag as a difference.
        opts = {"dialect": self.dialect, "comments": False, "normalize_functions": "upper"}
        a = original.sql(**opts)
        b = reparsed.sql(**opts)
        if a != b:
            raise UnsupportedSyntax("semantic drift detected between input and output")

    def _render_statement(self, node: exp.Expression, offset: int) -> list[str]:
        if isinstance(node, exp.Select):
            return self._render_select(node, offset)
        if isinstance(node, (exp.Union, exp.Except, exp.Intersect)):
            return self._render_setop(node, offset)
        if isinstance(node, exp.Update):
            return self._render_update(node, offset)
        if isinstance(node, exp.Delete):
            return self._render_delete(node, offset)
        if isinstance(node, exp.Insert):
            return self._render_insert(node, offset)
        raise UnsupportedSyntax(f"statement type {type(node).__name__}")

    # ------------------------------------------------------------- helpers

    @staticmethod
    def _arg(node: exp.Expression, *names: str):
        """args.get across sqlglot versions (e.g. 'from_' in >=30, 'from' before)."""
        for name in names:
            value = node.args.get(name)
            if value is not None:
                return value
        return None

    def _gen(self, node: exp.Expression) -> str:
        # sqlglot renders Not(Is(a, b)) as "NOT a IS b"; the guide-friendly
        # spelling is "a IS NOT b" and it parses back to the identical tree.
        if isinstance(node, exp.Not) and isinstance(node.this, exp.Is):
            is_ = node.this
            return f"{self._gen(is_.this)} IS NOT {self._gen(is_.expression)}"
        return node.sql(dialect=self.dialect, normalize_functions="upper")

    @staticmethod
    def _kw(offset: int, river: int, keyword: str, rest: str = "") -> str:
        pad = " " * max(offset + river - len(keyword), 0)
        line = pad + keyword
        if rest:
            line += " " + rest
        return line

    def _river(self, node: exp.Select) -> int:
        widths = [len("SELECT")]
        arg_kw = [
            (("from_", "from"), "FROM"),
            (("where",), "WHERE"),
            (("group",), "GROUP BY"),
            (("having",), "HAVING"),
            (("qualify",), "QUALIFY"),
            (("order",), "ORDER BY"),
            (("limit",), "LIMIT"),
            (("offset",), "OFFSET"),
            (("with_", "with"), "WITH"),
        ]
        for names, kw in arg_kw:
            if self._arg(node, *names):
                widths.append(len(kw))
        return max(MIN_RIVER, *widths)

    @staticmethod
    def _split_bool(cond: exp.Expression) -> list[tuple[str | None, exp.Expression]]:
        """Flatten the top-level AND/OR chain into (connector, condition) pairs."""
        if isinstance(cond, exp.And):
            op, kw = exp.And, "AND"
        elif isinstance(cond, exp.Or):
            op, kw = exp.Or, "OR"
        else:
            return [(None, cond)]
        items: list[exp.Expression] = []

        def walk(n: exp.Expression) -> None:
            if isinstance(n, op):
                walk(n.left)
                walk(n.right)
            else:
                items.append(n)

        walk(cond)
        return [(None, items[0])] + [(kw, i) for i in items[1:]]

    # ------------------------------------------------------ subquery embed

    def _embed_query(self, qnode: exp.Expression, prefix: str) -> list[str]:
        """Render ``prefix(SELECT ...`` with the sub-river anchored just after
        the opening parenthesis. Caller appends the closing parenthesis and any
        alias to the last returned line."""
        q = _unwrap(qnode)
        if not isinstance(q, exp.Select):
            # set ops etc. inside parens: keep inline, semantics guard has our back
            return [prefix + "(" + self._gen(q)]
        paren_col = len(prefix)
        sub_river = self._river(q)
        sub_offset = paren_col + 1 - (sub_river - len("SELECT"))
        if sub_offset < 0:
            sub_offset = 0
        lines = self._render_select(q, sub_offset)
        out = [prefix + "(" + lines[0].lstrip()]
        out.extend(lines[1:])
        return out

    # ------------------------------------------------------------- SELECT

    def _render_select(self, node: exp.Select, offset: int) -> list[str]:
        unknown = [
            k for k, v in node.args.items()
            if v not in (None, [], False) and k not in _KNOWN_SELECT_ARGS
            and not (k in ("kind", "hint", "operation_modifiers", "exclude") and not v)
        ]
        if unknown:
            raise UnsupportedSyntax(f"SELECT arg(s) {unknown}")

        river = self._river(node)
        cont = " " * (offset + river + 1)
        lines: list[str] = []

        with_ = self._arg(node, "with_", "with")
        if with_:
            self._render_with(with_, offset, river, lines)

        # ---- SELECT list
        distinct = node.args.get("distinct")
        head_line = self._kw(offset, river, "SELECT")
        if distinct:
            head_line += " " + self._gen(distinct)
        items = node.expressions
        if not items:
            raise UnsupportedSyntax("SELECT without projections")
        items_col = len(head_line) + 1
        item_cont = " " * items_col

        rendered_items = [self._gen(i) for i in items]
        complex_item = any(self._is_block_item(i) for i in items)
        inline = (
            not complex_item
            and len(head_line) + 1 + len(", ".join(rendered_items)) <= self.max_line
        )
        if inline:
            lines.append(head_line + " " + ", ".join(rendered_items))
        else:
            for idx, item in enumerate(items):
                prefix = head_line + " " if idx == 0 else item_cont
                comma = "," if idx < len(items) - 1 else ""
                lines.extend(self._render_select_item(item, prefix, items_col, comma))

        # ---- FROM
        from_ = self._arg(node, "from_", "from")
        if from_:
            self._render_from(from_.this, offset, river, lines)

        # ---- JOINs
        joins = node.args.get("joins") or []
        prev_qualified = False
        for join in joins:
            qualified = bool(join.side or join.kind)
            if qualified and prev_qualified:
                lines.append("")
            self._render_join(join, offset, river, lines)
            prev_qualified = qualified

        # ---- WHERE
        where = node.args.get("where")
        if where:
            self._render_conditions("WHERE", where.this, offset, river, lines)

        # ---- GROUP BY
        group = node.args.get("group")
        if group:
            self._render_expr_list("GROUP BY", group.expressions, offset, river, lines)

        # ---- HAVING
        having = node.args.get("having")
        if having:
            self._render_conditions("HAVING", having.this, offset, river, lines)

        # ---- QUALIFY
        qualify = node.args.get("qualify")
        if qualify:
            self._render_conditions("QUALIFY", qualify.this, offset, river, lines)

        # ---- ORDER BY
        order = node.args.get("order")
        if order:
            self._render_expr_list("ORDER BY", order.expressions, offset, river, lines)

        # ---- LIMIT / OFFSET
        limit = node.args.get("limit")
        if limit:
            lines.append(self._kw(offset, river, "LIMIT", self._gen(limit.expression)))
        off = node.args.get("offset")
        if off:
            lines.append(self._kw(offset, river, "OFFSET", self._gen(off.expression)))

        return lines

    # ------------------------------------------------------- select items

    @staticmethod
    def _is_block_item(item: exp.Expression) -> bool:
        inner = item.this if isinstance(item, exp.Alias) else item
        return isinstance(inner, (exp.Subquery, exp.Case)) or (
            isinstance(item, exp.Subquery)
        )

    def _render_select_item(
        self, item: exp.Expression, prefix: str, col: int, comma: str
    ) -> list[str]:
        alias = ""
        inner = item
        if isinstance(item, exp.Alias):
            alias = item.alias
            inner = item.this
        elif isinstance(item, exp.Subquery) and item.alias:
            alias = item.alias
            inner = item

        if isinstance(inner, exp.Subquery) or (
            isinstance(inner, exp.Select) and isinstance(item, exp.Subquery)
        ):
            sub = _unwrap(inner)
            lines = self._embed_query(sub, prefix)
            lines[-1] += ")" + (f" AS {alias}" if alias else "") + comma
            return lines

        if isinstance(inner, exp.Case):
            return self._render_case(inner, prefix, col, alias, comma)

        return [prefix + self._gen(item) + comma]

    def _render_case(
        self, case: exp.Case, prefix: str, col: int, alias: str, comma: str
    ) -> list[str]:
        cont = " " * col
        head = "CASE"
        operand = case.args.get("this")
        if operand is not None:
            head += " " + self._gen(operand)
        lines = [prefix + head]
        for if_ in case.args.get("ifs") or []:
            lines.append(
                cont + "WHEN " + self._gen(if_.this) + " THEN " + self._gen(if_.args["true"])
            )
        default = case.args.get("default")
        if default is not None:
            lines.append(cont + "ELSE " + self._gen(default))
        lines.append(cont + "END" + (f" AS {alias}" if alias else "") + comma)
        return lines

    # ------------------------------------------------------------- FROM

    def _render_from(self, src: exp.Expression, offset: int, river: int, lines: list[str]) -> None:
        kw_prefix = self._kw(offset, river, "FROM") + " "
        if isinstance(src, exp.Subquery):
            sub = _unwrap(src)
            embedded = self._embed_query(sub, kw_prefix)
            alias = src.alias
            embedded[-1] += ")" + (f" AS {alias}" if alias else "")
            lines.extend(embedded)
        else:
            lines.append(kw_prefix + self._gen(src))

    # ------------------------------------------------------------- JOINs

    def _render_join(self, join: exp.Join, offset: int, river: int, lines: list[str]) -> None:
        side = (join.side or "").upper()
        kind = (join.kind or "").upper()
        qualified = bool(side or kind)
        words = [w for w in (side, kind, "JOIN") if w]
        join_kw = " ".join(words)

        cont_col = offset + river + 1
        if qualified:
            base = " " * cont_col
            on_prefix = base + "ON "
            and_indent = base + "   "
        else:
            base = self._kw(offset, river, join_kw) + " "
            on_prefix = None  # ON gets river alignment
            and_indent = None

        target = join.this
        if qualified:
            head = base + join_kw + " "
        else:
            head = base

        if isinstance(target, exp.Subquery):
            sub = _unwrap(target)
            embedded = self._embed_query(sub, head)
            alias = target.alias
            embedded[-1] += ")" + (f" AS {alias}" if alias else "")
            lines.extend(embedded)
        else:
            lines.append(head + self._gen(target))

        using = join.args.get("using")
        if using:
            using_txt = "USING (" + ", ".join(self._gen(u) for u in using) + ")"
            if qualified:
                lines.append(" " * cont_col + using_txt)
            else:
                lines.append(self._kw(offset, river, "USING",
                                      "(" + ", ".join(self._gen(u) for u in using) + ")"))
            return

        on = join.args.get("on")
        if on is None:
            return
        parts = self._split_bool(on)
        if qualified:
            for i, (conn, cond) in enumerate(parts):
                if i == 0:
                    lines.append(on_prefix + self._gen(cond))
                else:
                    lines.append(and_indent + conn + " " + self._gen(cond))
        else:
            for i, (conn, cond) in enumerate(parts):
                kw = "ON" if i == 0 else conn
                lines.append(self._kw(offset, river, kw, self._gen(cond)))

    # ----------------------------------------------- WHERE / HAVING / QUALIFY

    def _render_conditions(
        self, keyword: str, condition: exp.Expression, offset: int, river: int, lines: list[str]
    ) -> None:
        parts = self._split_bool(condition)
        for i, (conn, cond) in enumerate(parts):
            kw = keyword if i == 0 else conn
            self._emit_condition(kw, cond, offset, river, lines)

    def _emit_condition(
        self, kw: str, cond: exp.Expression, offset: int, river: int, lines: list[str]
    ) -> None:
        cont = " " * (offset + river + 1)

        negated = False
        inner = cond
        if isinstance(cond, exp.Not) and isinstance(cond.this, (exp.In, exp.Exists)):
            negated = True
            inner = cond.this

        # <expr> [NOT] IN (SELECT ...)
        if isinstance(inner, exp.In) and inner.args.get("query"):
            lhs = self._gen(inner.this)
            lines.append(self._kw(offset, river, kw, lhs + (" NOT IN" if negated else " IN")))
            sub_lines = self._embed_query(inner.args["query"], cont)
            sub_lines[-1] += ")"
            lines.extend(sub_lines)
            return

        # [NOT] EXISTS (SELECT ...)
        if isinstance(inner, exp.Exists):
            lines.append(self._kw(offset, river, kw, ("NOT " if negated else "") + "EXISTS"))
            sub_lines = self._embed_query(inner.this, cont)
            sub_lines[-1] += ")"
            lines.extend(sub_lines)
            return

        # <expr> <op> (SELECT ...)
        if type(cond) in _CMP_OPS and isinstance(cond.expression, exp.Subquery):
            op = _CMP_OPS[type(cond)]
            lines.append(self._kw(offset, river, kw, self._gen(cond.this) + " " + op))
            sub_lines = self._embed_query(cond.expression, cont)
            sub_lines[-1] += ")"
            lines.extend(sub_lines)
            return

        lines.append(self._kw(offset, river, kw, self._gen(cond)))

    # -------------------------------------------------- GROUP BY / ORDER BY

    def _render_expr_list(
        self, keyword: str, exprs: list, offset: int, river: int, lines: list[str]
    ) -> None:
        rendered = [self._gen(e) for e in exprs]
        head = self._kw(offset, river, keyword)
        joined = ", ".join(rendered)
        if len(head) + 1 + len(joined) <= self.max_line:
            lines.append(head + " " + joined)
            return
        cont = " " * (len(head) + 1)
        for i, r in enumerate(rendered):
            prefix = head + " " if i == 0 else cont
            comma = "," if i < len(rendered) - 1 else ""
            lines.append(prefix + r + comma)

    # ------------------------------------------------------------- WITH

    def _render_with(self, with_: exp.With, offset: int, river: int, lines: list[str]) -> None:
        cont_col = offset + river + 1
        recursive = " RECURSIVE" if with_.args.get("recursive") else ""
        ctes = with_.expressions
        for idx, cte in enumerate(ctes):
            alias_node = cte.args.get("alias")
            name = self._gen(alias_node) if alias_node is not None else cte.alias
            if idx == 0:
                head = self._kw(offset, river, "WITH") + recursive + " " + name + " AS ("
            else:
                head = " " * cont_col + name + " AS ("
            lines.append(head)
            body = self._render_query_block(cte.this, cont_col)
            lines.extend(body)
            lines.append(" " * cont_col + (")," if idx < len(ctes) - 1 else ")"))
        lines.append("")

    def _render_query_block(self, node: exp.Expression, offset: int) -> list[str]:
        node = _unwrap(node)
        if isinstance(node, exp.Select):
            return self._render_select(node, offset)
        if isinstance(node, (exp.Union, exp.Except, exp.Intersect)):
            return self._render_setop(node, offset)
        raise UnsupportedSyntax(f"query block type {type(node).__name__}")

    # --------------------------------------------------------- set operations

    def _render_setop(self, node: exp.Expression, offset: int) -> list[str]:
        with_ = self._arg(node, "with_", "with")
        lines: list[str] = []
        if with_:
            self._render_with(with_, offset, MIN_RIVER, lines)

        operands: list[exp.Expression] = []
        ops: list[str] = []

        def flatten(n: exp.Expression) -> None:
            if isinstance(n, (exp.Union, exp.Except, exp.Intersect)):
                flatten(n.this)
                kw = type(n).__name__.upper()
                if not n.args.get("distinct", True):
                    kw += " ALL"
                ops.append(kw)
                operands.append(n.expression)
            else:
                operands.insert(0, n)

        flatten(node)

        for i, operand in enumerate(operands):
            parenthesized = isinstance(operand, (exp.Subquery, exp.Paren))
            q = _unwrap(operand)
            if parenthesized:
                embedded = self._embed_query(q, " " * offset)
                embedded[-1] += ")"
                lines.extend(embedded)
            else:
                lines.extend(self._render_query_block(q, offset))
            if i < len(ops):
                lines.append("")
                lines.append(" " * (offset + 2) + ops[i])
                lines.append("")

        order = node.args.get("order")
        if order:
            self._render_expr_list("ORDER BY", order.expressions, offset, len("ORDER BY"), lines)
        limit = node.args.get("limit")
        if limit:
            lines.append(self._kw(offset, MIN_RIVER, "LIMIT", self._gen(limit.expression)))
        return lines

    # ------------------------------------------------------------- UPDATE

    def _render_update(self, node: exp.Update, offset: int) -> list[str]:
        river = MIN_RIVER
        lines = [self._kw(offset, river, "UPDATE", self._gen(node.this))]
        sets = node.expressions
        cont = " " * (offset + river + 1)
        for i, e in enumerate(sets):
            comma = "," if i < len(sets) - 1 else ""
            if i == 0:
                lines.append(self._kw(offset, river, "SET", self._gen(e) + comma))
            else:
                lines.append(cont + self._gen(e) + comma)
        from_ = self._arg(node, "from_", "from")
        if from_:
            self._render_from(from_.this, offset, river, lines)
        where = node.args.get("where")
        if where:
            self._render_conditions("WHERE", where.this, offset, river, lines)
        return lines

    # ------------------------------------------------------------- DELETE

    def _render_delete(self, node: exp.Delete, offset: int) -> list[str]:
        river = MIN_RIVER
        lines = [self._kw(offset, river, "DELETE", "FROM " + self._gen(node.this))]
        where = node.args.get("where")
        if where:
            self._render_conditions("WHERE", where.this, offset, river, lines)
        return lines

    # ------------------------------------------------------------- INSERT

    def _render_insert(self, node: exp.Insert, offset: int) -> list[str]:
        target = node.this
        lines = [" " * offset + "INSERT INTO " + self._gen(target)]
        source = node.expression
        if isinstance(source, exp.Values):
            rows = source.expressions
            for i, row in enumerate(rows):
                comma = "," if i < len(rows) - 1 else ""
                if i == 0:
                    lines.append(" " * offset + "VALUES " + self._gen(row) + comma)
                else:
                    lines.append(" " * (offset + len("VALUES ")) + self._gen(row) + comma)
        elif source is not None:
            lines.extend(self._render_query_block(source, offset))
        return lines


def format_sql(sql: str, dialect: str | None = None, **kwargs) -> str:
    """Format ``sql`` in sqlstyle.guide river style."""
    return RiverFormatter(dialect=dialect, **kwargs).format(sql)
