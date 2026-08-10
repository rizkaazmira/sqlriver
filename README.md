# sqlriver

Format SQL in the river style of [sqlstyle.guide](https://www.sqlstyle.guide) (Simon Holywell), powered by [sqlglot](https://github.com/tobymao/sqlglot).

Root keywords are right-aligned onto a shared character boundary — the "river" — with implementation detail left-aligned on the other side:

```sql
SELECT r.last_name,
       (SELECT MAX(YEAR(championship_date))
          FROM champions AS c
         WHERE c.last_name = r.last_name
           AND c.confirmed = 'Y') AS last_championship_year
  FROM riders AS r
 WHERE r.last_name IN
       (SELECT c.last_name
          FROM champions AS c
         WHERE YEAR(championship_date) > '2008'
           AND c.confirmed = 'Y');
```

## Install

```bash
pip install .
```

Requires Python ≥ 3.10 and sqlglot ≥ 25.

## Usage

```python
from sqlriver import format_sql

print(format_sql("select a from t where a > 1", dialect="bigquery"))
```

CLI (stdin or files):

```bash
echo "select a from t" | sqlriver
sqlriver --dialect bigquery query.sql          # print formatted
sqlriver --dialect bigquery -i query.sql       # rewrite in place
sqlriver --check query.sql                     # CI mode: exit 1 if unformatted
```

## Layout rules encoded

- Root keywords (`SELECT`, `FROM`, `WHERE`, `GROUP BY`, `HAVING`, `QUALIFY`, `ORDER BY`, `LIMIT`, `OFFSET`, `WITH`) right-align so they all end on one boundary. The river widens automatically when a wider keyword (e.g. `ORDER BY`) is present in the scope.
- Reserved keywords and function names are uppercased; identifiers are left untouched.
- `AS` is always emitted for column and table aliases.
- Newline before every `AND` / `OR`, right-aligned into the river.
- Qualified joins (`INNER JOIN`, `LEFT JOIN`, …) sit on the right side of the river with `ON` beneath them and extra conditions indented three further spaces; consecutive qualified joins are separated by a blank line. Bare `JOIN` is the guide's exception and sits before the river with `ON` right-aligned.
- Subqueries — scalar subqueries in the projection list, `IN (SELECT …)`, `EXISTS`, comparisons against subqueries, derived tables in `FROM`, and subqueries as join targets — recurse with their own river anchored just after the opening parenthesis.
- Each CTE body gets its own river indented to the right side of the outer river, closing parenthesis on its own line; a blank line separates the `WITH` block from the main query.
- Top-level `CASE` expressions in the projection list break `WHEN`/`ELSE`/`END` onto aligned lines.
- Set operations render each operand in river style with the operator (`UNION ALL`, …) on its own line between blank lines; parenthesized operands keep their parentheses.
- `UPDATE` / `DELETE` / `INSERT … VALUES` follow the guide's examples (`SET` right-aligned, `VALUES` rows aligned under the first row).
- Short projection / `GROUP BY` / `ORDER BY` lists stay on one line while they fit the line budget (`max_line`, default 78); otherwise one item per line.

## Safety model

After rendering, the output is re-parsed and its canonical sqlglot form is compared against the input's. If they differ — or the statement contains a construct with no river layout (e.g. `CREATE TABLE`, `PIVOT`, lateral joins) — the formatter falls back to sqlglot's own pretty printer rather than emit anything semantically different. Fallbacks are recorded on `RiverFormatter.warnings`. Pass `fallback=False` to raise instead.

Formatting is idempotent: `format(format(x)) == format(x)`.

## Known limitations

- Comments survive only where sqlglot attaches them to expressions that render inline; statement-level comment placement is not preserved.
- Strict river alignment means a wide keyword inside a nested derived table (e.g. `GROUP BY` in a subquery) can extend slightly left of its opening parenthesis. This is intentional: alignment beats containment, as in the guide.
- `CREATE` syntax (the guide's four-space column-definition rules) is not implemented; DDL falls back to sqlglot pretty.
- Mixed `AND`/`OR` chains split only on the top-level connective; the opposite-precedence group stays inline.

## Verification

Two suites, both green:

- `tests/test_scenarios.py` (pytest, 58 checks) — 16 scenarios covering multiple CTEs (including CTE-referencing-CTE and CTEs containing joins and `IN` subqueries), nested derived tables, correlated scalar subqueries, `NOT IN` / `EXISTS`, join-on-subquery, set operations, `CASE`, DML — each checked for semantic round trip, idempotency, **no silent fallback**, and river-shape assertions, plus a character-exact reproduction of the guide's subquery example.
- `tests/run_checks.py` (no pytest needed, 23 checks) — golden character-exact layouts, a 28-query property corpus, and option/error behaviour.

```bash
python -m pytest tests/
python tests/run_checks.py
```

## License

MIT. The style itself is CC BY-SA 4.0 by Simon Holywell.
