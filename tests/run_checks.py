#!/usr/bin/env python
# Standalone check runner (no pytest needed): python tests/run_checks.py
# Verifies golden river layouts, semantic preservation, no-fallback for the
# corpus, idempotency, and option behaviour. Prints a pass/fail summary.

import sqlglot

from sqlriver import format_sql, RiverFormatter, UnsupportedSyntax

# ============================== Test cases ==============================

import traceback

NL = chr(10)
RESULTS = []


def check(name):
    def deco(fn):
        try:
            fn()
        except AssertionError as exc:
            RESULTS.append((name, 'FAIL', str(exc)))
        except Exception:
            RESULTS.append((name, 'ERROR', traceback.format_exc(limit=4)))
        else:
            RESULTS.append((name, 'PASS', ''))
        return fn
    return deco


def canon(sql, dialect=None):
    """Normalised one-line rendering, used for semantic comparison."""
    return sqlglot.parse_one(sql, read=dialect).sql(
        dialect=dialect, comments=False, normalize_functions='upper'
    )


def block(text):
    return NL.join('    | ' + line for line in text.splitlines())


def assert_layout(sql, expected, **kwargs):
    got = format_sql(sql, **kwargs)
    want = NL.join(expected) + NL
    if got != want:
        raise AssertionError(
            'input:    ' + sql + NL + 'expected:' + NL + block(want)
            + NL + 'actual:' + NL + block(got)
        )


# ------------------------------------------------------ golden layouts

@check('select / where / and river')
def _():
    assert_layout(
        'SELECT a, b FROM t WHERE x = 1 AND y = 2',
        [
            'SELECT a, b',
            '  FROM t',
            ' WHERE x = 1',
            '   AND y = 2;',
        ],
    )


@check('group by widens the river')
def _():
    assert_layout(
        'SELECT dept, COUNT(*) AS n FROM emp GROUP BY dept '
        'HAVING COUNT(*) > 5 ORDER BY n DESC LIMIT 10',
        [
            '  SELECT dept, COUNT(*) AS n',
            '    FROM emp',
            'GROUP BY dept',
            '  HAVING COUNT(*) > 5',
            'ORDER BY n DESC',
            '   LIMIT 10;',
        ],
    )


@check('long select list wraps under first item')
def _():
    assert_layout(
        'SELECT alpha_column_one, beta_column_two, gamma_column_three, '
        'delta_column_four FROM t',
        [
            'SELECT alpha_column_one,',
            '       beta_column_two,',
            '       gamma_column_three,',
            '       delta_column_four',
            '  FROM t;',
        ],
    )


@check('bare JOIN keeps ON in the river')
def _():
    assert_layout(
        'SELECT a.x FROM a JOIN b ON a.id = b.id',
        [
            'SELECT a.x',
            '  FROM a',
            '  JOIN b',
            '    ON a.id = b.id;',
        ],
    )


@check('qualified JOIN indents right of the river')
def _():
    assert_layout(
        'SELECT a.x FROM a INNER JOIN b ON a.id = b.id AND b.ok = TRUE',
        [
            'SELECT a.x',
            '  FROM a',
            '       INNER JOIN b',
            '       ON a.id = b.id',
            '          AND b.ok = TRUE;',
        ],
    )


@check('subquery in FROM hugs the parenthesis')
def _():
    assert_layout(
        'SELECT s.x FROM (SELECT x FROM t WHERE y = 1) AS s',
        [
            'SELECT s.x',
            '  FROM (SELECT x',
            '          FROM t',
            '         WHERE y = 1) AS s;',
        ],
    )


@check('CASE expression is laid out as a block')
def _():
    assert_layout(
        "SELECT CASE WHEN a > 1 THEN 'big' ELSE 'small' END AS size FROM t",
        [
            'SELECT CASE',
            "       WHEN a > 1 THEN 'big'",
            "       ELSE 'small'",
            '       END AS size',
            '  FROM t;',
        ],
    )


@check('UPDATE / SET layout')
def _():
    assert_layout(
        'UPDATE t SET a = 1, b = 2 WHERE id = 3',
        [
            'UPDATE t',
            '   SET a = 1,',
            '       b = 2',
            ' WHERE id = 3;',
        ],
    )


@check('DELETE layout')
def _():
    assert_layout(
        'DELETE FROM t WHERE id = 5',
        [
            'DELETE FROM t',
            ' WHERE id = 5;',
        ],
    )


@check('INSERT ... VALUES layout')
def _():
    assert_layout(
        'INSERT INTO t VALUES (1, 2), (3, 4)',
        [
            'INSERT INTO t',
            'VALUES (1, 2),',
            '       (3, 4);',
        ],
    )


@check('UNION ALL operands separated by the operator')
def _():
    assert_layout(
        'SELECT a FROM t UNION ALL SELECT a FROM u',
        [
            'SELECT a',
            '  FROM t',
            '',
            '  UNION ALL',
            '',
            'SELECT a',
            '  FROM u;',
        ],
    )


@check('IS NOT NULL is spelled the guide way')
def _():
    assert_layout(
        'SELECT a FROM t WHERE b IS NOT NULL',
        [
            'SELECT a',
            '  FROM t',
            ' WHERE b IS NOT NULL;',
        ],
    )


@check('IN (subquery) breaks onto its own block')
def _():
    assert_layout(
        'SELECT a FROM t WHERE a IN (SELECT b FROM u WHERE c = 1)',
        [
            'SELECT a',
            '  FROM t',
            ' WHERE a IN',
            '       (SELECT b',
            '          FROM u',
            '         WHERE c = 1);',
        ],
    )


# ------------------------------------------------------ property tests

CORPUS = [
    'SELECT a, b FROM t',
    'SELECT * FROM t',
    'SELECT DISTINCT a FROM t WHERE b IS NOT NULL',
    'SELECT a FROM t WHERE a = 1 AND b = 2 OR c = 3',
    'SELECT a FROM t WHERE a = 1 AND b = 2 AND c = 3',
    'SELECT dept, COUNT(*) AS n FROM emp GROUP BY dept HAVING COUNT(*) > 5 '
    'ORDER BY n DESC, dept LIMIT 10 OFFSET 5',
    'SELECT a.id, b.name FROM a INNER JOIN b ON a.id = b.a_id AND b.ok = TRUE '
    'LEFT JOIN c ON c.b_id = b.id',
    'SELECT a.x FROM a JOIN b ON a.id = b.id',
    'SELECT a.x FROM a JOIN b USING (id)',
    'SELECT a.x FROM a LEFT JOIN b USING (id, tenant)',
    'SELECT s.x FROM (SELECT x FROM t WHERE y = 1) AS s',
    'SELECT a, (SELECT MAX(x) FROM t2) AS mx FROM t1',
    'SELECT a FROM t WHERE a IN (SELECT b FROM u WHERE c = 1)',
    'SELECT a FROM t WHERE a NOT IN (SELECT b FROM u)',
    'SELECT a FROM t WHERE EXISTS (SELECT 1 FROM u WHERE u.t_id = t.id)',
    'SELECT a FROM t WHERE NOT EXISTS (SELECT 1 FROM u WHERE u.t_id = t.id)',
    'SELECT a FROM t WHERE a > (SELECT AVG(b) FROM u)',
    "SELECT CASE WHEN a > 1 THEN 'big' WHEN a = 1 THEN 'one' ELSE 'small' END AS bucket FROM t",
    'WITH x AS (SELECT a FROM t) SELECT a FROM x',
    'WITH x AS (SELECT a FROM t), y AS (SELECT a FROM x WHERE a > 1) '
    'SELECT y.a FROM y JOIN x ON x.a = y.a',
    'SELECT a FROM t UNION ALL SELECT a FROM u',
    'SELECT a FROM t UNION SELECT a FROM u ORDER BY a',
    'SELECT a FROM t EXCEPT SELECT a FROM u',
    'UPDATE t SET a = 1, b = 2 WHERE id = 3',
    'DELETE FROM t WHERE id = 5',
    'INSERT INTO t VALUES (1, 2), (3, 4)',
    'INSERT INTO t SELECT a, b FROM u WHERE a > 0',
    'SELECT alpha_column_one, beta_column_two, gamma_column_three, '
    'delta_column_four FROM t',
]


@check('semantics preserved for whole corpus')
def _():
    bad = []
    for sql in CORPUS:
        try:
            if canon(format_sql(sql)) != canon(sql):
                bad.append(sql)
        except Exception as exc:
            bad.append(sql + '  -> ' + repr(exc))
    if bad:
        raise AssertionError('drift for:' + NL + NL.join('  ' + b for b in bad))


@check('no fallback needed for corpus (river layout really used)')
def _():
    fell_back = []
    for sql in CORPUS:
        f = RiverFormatter()
        f.format(sql)
        if f.warnings:
            fell_back.append(sql + '  -> ' + f.warnings[0])
    if fell_back:
        raise AssertionError(NL.join('  ' + b for b in fell_back))


@check('formatting is idempotent')
def _():
    unstable = []
    for sql in CORPUS:
        once = format_sql(sql)
        twice = format_sql(once)
        if once != twice:
            unstable.append(sql + NL + block(once) + NL + '  vs' + NL + block(twice))
    if unstable:
        raise AssertionError(NL.join(unstable))


ROOT_KWS = ('GROUP BY', 'ORDER BY', 'SELECT', 'WHERE', 'HAVING', 'QUALIFY',
            'OFFSET', 'LIMIT', 'FROM', 'AND', 'OR')


def river_columns(text):
    cols = set()
    for line in text.splitlines():
        body = line.lstrip(' ')
        indent = len(line) - len(body)
        for kw in ROOT_KWS:
            if body == kw or body.startswith(kw + ' '):
                cols.add(indent + len(kw))
                break
    return cols


@check('root keywords all end on one column (single-table queries)')
def _():
    simple = [
        'SELECT a, b FROM t WHERE x = 1 AND y = 2',
        'SELECT a FROM t GROUP BY a HAVING COUNT(*) > 1 ORDER BY a LIMIT 3',
        'SELECT a FROM t WHERE x = 1 OR y = 2 ORDER BY a OFFSET 2',
        'UPDATE t SET a = 1 WHERE id = 3',
    ]
    bad = []
    for sql in simple:
        out = format_sql(sql).rstrip(';' + NL)
        cols = river_columns(out)
        if len(cols) != 1:
            bad.append(sql + ' -> columns ' + repr(sorted(cols)) + NL + block(out))
    if bad:
        raise AssertionError(NL.join(bad))


# -------------------------------------------------------- options / errors

@check('semicolon=False omits terminators')
def _():
    out = format_sql('SELECT a FROM t', semicolon=False)
    assert ';' not in out, repr(out)
    assert out == 'SELECT a' + NL + '  FROM t' + NL, repr(out)


@check('multiple statements separated by a blank line')
def _():
    out = format_sql('SELECT a FROM t; SELECT b FROM u')
    expected = NL.join([
        'SELECT a',
        '  FROM t;',
        '',
        'SELECT b',
        '  FROM u;',
    ]) + NL
    assert out == expected, block(out)


@check('unsupported statement falls back and warns')
def _():
    f = RiverFormatter()
    out = f.format('CREATE TABLE t (a INT)')
    assert 'CREATE TABLE' in out, out
    assert f.warnings, 'expected a fallback warning'
    assert 'fell back' in f.warnings[0], f.warnings


@check('fallback=False raises UnsupportedSyntax')
def _():
    try:
        RiverFormatter(fallback=False).format('CREATE TABLE t (a INT)')
    except UnsupportedSyntax:
        return
    raise AssertionError('expected UnsupportedSyntax')


@check('warnings list is reset between calls')
def _():
    f = RiverFormatter()
    f.format('CREATE TABLE t (a INT)')
    assert f.warnings
    f.format('SELECT a FROM t')
    assert f.warnings == [], f.warnings


@check('dialect is honoured')
def _():
    out = format_sql('SELECT a FROM `proj.ds.tbl`', dialect='bigquery')
    assert canon(out, 'bigquery') == canon('SELECT a FROM `proj.ds.tbl`', 'bigquery'), out


# ----------------------------------------------------------------- report

passed = sum(1 for r in RESULTS if r[1] == 'PASS')
print(str(passed) + '/' + str(len(RESULTS)) + ' checks passed')
print()
for name, status, detail in RESULTS:
    print(('  ok   ' if status == 'PASS' else '  ' + status + ' ') + name)
for name, status, detail in RESULTS:
    if status != 'PASS':
        print()
        print('=' * 70)
        print(status + ': ' + name)
        print(detail)

print()
print('=' * 70)
print('sample output')
print()
print(format_sql(
    'SELECT r.name, COUNT(*) AS total FROM riders AS r '
    'INNER JOIN races AS ra ON ra.rider_id = r.id AND ra.finished = TRUE '
    'WHERE r.country IN (SELECT code FROM countries WHERE continent = 1) '
    'GROUP BY r.name HAVING COUNT(*) > 3 ORDER BY total DESC LIMIT 20'
))
