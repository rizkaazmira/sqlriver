"""Scenario verification for sqlriver.

Every scenario is checked three ways:
1. semantic round trip — the formatted SQL must parse back to the same
   canonical sqlglot rendering as the input (no clause dropped or altered)
2. idempotency — format(format(x)) == format(x)
3. shape assertions on the river layout itself
"""

import re

import pytest
import sqlglot

from sqlriver import format_sql

SCENARIOS = {
    "simple": "select file_hash from file_system where file_name = '.vimrc'",
    "or_chain": (
        "select a.title, a.release_date, a.recording_date from albums as a "
        "where a.title = 'Charcoal Lane' or a.title = 'The New Danger'"
    ),
    "qualified_joins": (
        "select r.last_name from riders as r "
        "inner join bikes as b on r.bike_vin_num = b.vin_num and b.engine_tally > 2 "
        "inner join crew as c on r.crew_chief_last_name = c.last_name and c.chief = 'Y'"
    ),
    "bare_join": (
        "select r.last_name from riders as r join bikes as b on r.bike_vin_num = b.vin_num"
    ),
    "scalar_and_in_subqueries": (
        "select r.last_name, (select max(year(championship_date)) from champions as c "
        "where c.last_name = r.last_name and c.confirmed = 'Y') as last_championship_year "
        "from riders as r where r.last_name in (select c.last_name from champions as c "
        "where year(championship_date) > '2008' and c.confirmed = 'Y')"
    ),
    "nested_subqueries": (
        "select s.region, s.total from (select region, sum(amount) as total from "
        "(select region, amount from sales where amount > 0) as clean group by region) as s "
        "where s.total > (select avg(amount) * 3 from sales)"
    ),
    "multiple_ctes": (
        "with engine_rider as (select r.last_name, b.engine_tally from riders as r "
        "inner join bikes as b on r.bike_vin_num = b.vin_num), "
        "recent_champ as (select c.last_name from champions as c "
        "where year(c.championship_date) > 2008 and c.confirmed = 'Y') "
        "select er.last_name, er.engine_tally from engine_rider as er "
        "where er.last_name in (select rc.last_name from recent_champ as rc) "
        "order by er.engine_tally desc limit 10"
    ),
    "cte_with_aggregation": (
        "with metric_day as (select experiment_id, metric_name, count(*) as n, "
        "sum(value) as total from events group by experiment_id, metric_name) "
        "select experiment_id, metric_name, total / n as mean_value from metric_day "
        "where n > 100 having sum(total) > 0"
    ),
    "not_in_and_exists": (
        "select u.user_id from account as u where u.user_id not in "
        "(select b.user_id from banned as b) and exists "
        "(select 1 from session as s where s.user_id = u.user_id)"
    ),
    "join_on_subquery": (
        "select t.id, d.n from ticket as t inner join "
        "(select ticket_id, count(*) as n from comment group by ticket_id) as d "
        "on d.ticket_id = t.id"
    ),
    "union_all": (
        "(select f.species_name, avg(f.height) as average_height from flora as f "
        "where f.species_name = 'Banksia' or f.species_name = 'Sheoak' "
        "group by f.species_name) union all "
        "(select b.species_name, avg(b.height) as average_height from botanic_garden_flora as b "
        "where b.species_name = 'Banksia' group by b.species_name)"
    ),
    "case_expression": (
        "select case postcode when 'BN1' then 'Brighton' when 'EH1' then 'Edinburgh' "
        "end as city from office_locations where country = 'United Kingdom' "
        "and opening_time between 8 and 9 and postcode in ('EH1', 'BN1', 'NN1', 'KW1')"
    ),
    "update": (
        "update file_system set file_modified_date = '1980-02-22 13:19:01.00000', "
        "file_size = 209732 where file_name = '.vimrc'"
    ),
    "insert_values": (
        "insert into albums (title, release_date) values "
        "('Charcoal Lane', '1990-01-01'), ('The New Danger', '2008-01-01')"
    ),
    "delete": "delete from albums where title = 'The New Danger'",
    "cte_referencing_cte": (
        "with base as (select id, amount from ledger where amount <> 0), "
        "ranked as (select id, amount, row_number() over (order by amount desc) as rn "
        "from base) select id, amount from ranked where rn <= 5"
    ),
}


def canonical(sql: str, dialect=None) -> str:
    return sqlglot.parse_one(sql, read=dialect).sql(
        dialect=dialect, comments=False, normalize_functions="upper"
    )


@pytest.mark.parametrize("name,sql", SCENARIOS.items(), ids=list(SCENARIOS))
def test_semantic_round_trip(name, sql):
    formatted = format_sql(sql)
    assert canonical(formatted) == canonical(sql)


@pytest.mark.parametrize("name,sql", SCENARIOS.items(), ids=list(SCENARIOS))
def test_no_fallback(name, sql):
    """River layout must actually be used — catches sqlglot arg-name drift."""
    from sqlriver import RiverFormatter

    f = RiverFormatter()
    f.format(sql)
    assert not f.warnings, f.warnings


@pytest.mark.parametrize("name,sql", SCENARIOS.items(), ids=list(SCENARIOS))
def test_idempotent(name, sql):
    once = format_sql(sql)
    twice = format_sql(once)
    assert once == twice


def river_column(line: str) -> int:
    """End column of the leading keyword run on a river line."""
    m = re.match(r"^( *)([A-Z]+(?: [A-Z]+)?)", line)
    assert m, f"not a keyword line: {line!r}"
    return len(m.group(1)) + len(m.group(2))


def test_guide_example_exact():
    out = format_sql(SCENARIOS["scalar_and_in_subqueries"])
    expected = """SELECT r.last_name,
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
"""
    assert out == expected


def test_root_keywords_share_river():
    out = format_sql(SCENARIOS["multiple_ctes"])
    lines = out.splitlines()
    # main-query root keywords (outside CTE bodies) must end on one boundary
    roots = [l for l in lines if re.match(
        r"^ *(WITH|SELECT|FROM|WHERE|ORDER BY|LIMIT)\b", l) and not l.startswith("       ")]
    cols = {river_column(l) for l in roots}
    assert len(cols) == 1, f"river broken across {cols}:\n{out}"


def test_and_or_precede_river():
    out = format_sql(SCENARIOS["or_chain"])
    lines = out.splitlines()
    where = next(l for l in lines if "WHERE" in l)
    or_line = next(l for l in lines if l.lstrip().startswith("OR "))
    assert river_column(where) == river_column(or_line)


def test_subquery_opens_after_river():
    out = format_sql(SCENARIOS["scalar_and_in_subqueries"])
    lines = out.splitlines()
    in_line = next(l for l in lines if l.rstrip().endswith(" IN"))
    paren_line = lines[lines.index(in_line) + 1]
    assert paren_line.startswith(" " * 7 + "(SELECT")


def test_qualified_join_right_of_river():
    out = format_sql(SCENARIOS["qualified_joins"])
    lines = out.splitlines()
    join_lines = [l for l in lines if "INNER JOIN" in l]
    assert len(join_lines) == 2
    for jl in join_lines:
        assert jl.startswith(" " * 7 + "INNER JOIN")
    on_lines = [l for l in lines if l.lstrip().startswith("ON ")]
    for ol in on_lines:
        assert ol.startswith(" " * 7 + "ON ")
    and_lines = [l for l in lines if l.lstrip().startswith("AND ")]
    for al in and_lines:
        assert al.startswith(" " * 10 + "AND ")


def test_bare_join_before_river():
    out = format_sql(SCENARIOS["bare_join"])
    assert "\n  JOIN bikes AS b\n    ON r.bike_vin_num = b.vin_num" in out


def test_cte_bodies_have_own_river():
    out = format_sql(SCENARIOS["multiple_ctes"])
    lines = out.splitlines()
    with_line = next(l for l in lines if "WITH " in l)
    river = river_column(with_line)  # ORDER BY widens this river to 8
    body_col = river + 1
    assert with_line.endswith("engine_rider AS (")
    assert " " * body_col + "recent_champ AS (" in lines
    # closing parens aligned at the CTE body column
    assert " " * body_col + ")," in lines
    assert " " * body_col + ")" in lines


def test_multiple_statements():
    out = format_sql("select 1 as x; select 2 as y")
    assert out.count(";") == 2
    assert "\n\n" in out


def test_bigquery_dialect():
    sql = (
        "select experiment_id, date(timestamp_trunc(event_ts, day, 'Asia/Jakarta')) as event_date, "
        "count(distinct user_id) as users from `proj.dataset.events` "
        "where _partitiondate between '2026-08-01' and '2026-08-07' "
        "group by experiment_id, event_date qualify "
        "row_number() over (partition by experiment_id order by event_date) = 1"
    )
    formatted = format_sql(sql, dialect="bigquery")
    assert canonical(formatted, "bigquery") == canonical(sql, "bigquery")
    assert " QUALIFY " in formatted or "QUALIFY" in formatted


def test_fallback_preserves_semantics():
    # a construct with no river layout (e.g. CREATE TABLE) falls back to
    # sqlglot pretty instead of erroring or mangling
    sql = "create table t (id int, name varchar(10))"
    out = format_sql(sql)
    assert canonical(out) == canonical(sql)
