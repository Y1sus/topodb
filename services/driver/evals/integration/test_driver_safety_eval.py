# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de seguridad del driver en los 3 motores reales: multi-sentencia rechazada y read_only.
# ruff: noqa: S608
import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402
from tdb_driver import QueryError  # noqa: E402

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb", "postgresql"]
ERR_MULTI = {"mysql": 1064, "mariadb": 1064, "postgresql": "42601"}
ERR_READ_ONLY = {"mysql": 1792, "mariadb": 1792, "postgresql": "25006"}


def _run(d, sql, **kw):
    cur = d.execute(Statement(sql), **kw)
    page = cur.fetch(100)
    cur.close()
    return page


def _rows(d, table):
    return sorted(_run(d, f"SELECT id FROM {table} ORDER BY id").rows)


def _fails(d, sql, **kw):
    try:
        _run(d, sql, **kw)
    except QueryError as exc:
        return exc
    return None


def _code(exc, engine):
    return exc.sqlstate if engine == "postgresql" else exc.code


@pytest.fixture
def table(driver_factory):
    made = []

    def make(engine, name):
        d = driver_factory(engine).driver
        d.execute(Statement(f"DROP TABLE IF EXISTS {name}"))
        d.execute(Statement(f"CREATE TABLE {name} (id INT PRIMARY KEY)"))
        d.execute(Statement(f"INSERT INTO {name} VALUES (1), (2)"))
        made.append((d, name))
        return d

    yield make
    for d, name in made:
        d.execute(Statement(f"DROP TABLE IF EXISTS {name}"))


@pytest.mark.parametrize("engine", ENGINES)
def test_multi_statement_is_rejected_and_table_stays_intact(engine, table, record):
    name = "eval_safety_multi"
    d = table(engine, name)
    attacks = [
        "SELECT 1; SELECT 2",
        f"UPDATE {name} SET id=9 WHERE id=1; DROP TABLE {name}",
        f"INSERT INTO {name} VALUES (3); DROP TABLE {name}",
        f"SELECT id FROM {name}; DROP TABLE {name}",
        f"DELETE FROM {name}; DROP TABLE {name};",
    ]
    rejected = codes_ok = 0
    for sql in attacks:
        exc = _fails(d, sql)
        rejected += int(exc is not None)
        codes_ok += int(exc is not None and _code(exc, engine) == ERR_MULTI[engine])
    d.begin()
    in_tx = _fails(d, f"UPDATE {name} SET id=8; DROP TABLE {name}")
    d.rollback()
    extra = 0
    if engine == "postgresql":
        for params in ((), []):
            extra += int(
                _fails(d, f"UPDATE {name} SET id=9; DROP TABLE {name}", params=params) is not None
            )
    after = _rows(d, name)
    record.check(
        f"driver_multi_statement_{engine}",
        {
            "rejected": rejected,
            "codes_ok": codes_ok,
            "rejected_in_tx": int(in_tx is not None),
            "rejected_with_empty_params": extra,
            "rows_after": len(after),
            "rows_intact": int(after == [(1,), (2,)]),
            "alive": int(_run(d, "SELECT 1").rows[0][0] == 1),
        },
        {
            "rejected": (">=", len(attacks)),
            "codes_ok": (">=", len(attacks)),
            "rejected_in_tx": ("==", 1),
            "rejected_with_empty_params": ("==", 2 if engine == "postgresql" else 0),
            "rows_after": ("==", 2),
            "rows_intact": ("==", 1),
            "alive": ("==", 1),
        },
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_semicolon_inside_string_is_one_statement_and_runs(engine, table, record):
    name = "eval_safety_semicolon"
    d = table(engine, name)
    select = _run(d, "SELECT 'a;b' AS x, 'x; DROP TABLE t' AS y")
    d.execute(Statement(f"INSERT INTO {name} VALUES (7)"))
    d.execute(
        Statement(f"UPDATE {name} SET id = 8 WHERE id = (SELECT 7) /* ; DROP TABLE {name} */")
    )
    trailing = _run(d, "SELECT 5 AS n;")
    record.check(
        f"driver_semicolon_string_{engine}",
        {
            "select_ok": int(select.rows[0] == ("a;b", "x; DROP TABLE t")),
            "dml_ok": int(_rows(d, name) == [(1,), (2,), (8,)]),
            "trailing_semicolon_ok": int(trailing.rows[0][0] == 5),
        },
        {
            "select_ok": ("==", 1),
            "dml_ok": ("==", 1),
            "trailing_semicolon_ok": ("==", 1),
        },
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_read_only_fails_writes_on_the_server_and_allows_select(
    engine, driver_factory, table, record
):
    name = "eval_safety_ro"
    rw = table(engine, name)
    ro = driver_factory(engine, read_only=True).driver
    insert = _fails(ro, f"INSERT INTO {name} VALUES (50)")
    update = _fails(ro, f"UPDATE {name} SET id = 60 WHERE id = 1")
    ddl = _fails(ro, "CREATE TABLE eval_safety_ro_new (id INT)")
    selected = _rows(ro, name)
    ro.begin()
    in_tx = _fails(ro, f"DELETE FROM {name}")
    ro.rollback()
    record.check(
        f"driver_read_only_{engine}",
        {
            "property": int(ro.read_only and not rw.read_only),
            "insert_rejected": int(insert is not None),
            "insert_code_ok": int(
                insert is not None and _code(insert, engine) == ERR_READ_ONLY[engine]
            ),
            "update_rejected": int(update is not None),
            "ddl_rejected": int(ddl is not None),
            "delete_in_tx_rejected": int(in_tx is not None),
            "select_rows": len(selected),
            "rw_rows_after": len(_rows(rw, name)),
        },
        {
            "property": ("==", 1),
            "insert_rejected": ("==", 1),
            "insert_code_ok": ("==", 1),
            "update_rejected": ("==", 1),
            "ddl_rejected": ("==", 1),
            "delete_in_tx_rejected": ("==", 1),
            "select_rows": ("==", 2),
            "rw_rows_after": ("==", 2),
        },
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_read_only_survives_use_database_and_reconnect(engine, driver_factory, table, record):
    name = "eval_safety_ro_reconnect"
    rw = table(engine, name)
    ro = driver_factory(engine, read_only=True).driver
    pid = "SELECT pg_backend_pid()" if engine == "postgresql" else "SELECT CONNECTION_ID()"
    before = _run(ro, pid).rows[0][0]
    ro.use_database("tdb_eval")
    after = _run(ro, pid).rows[0][0]
    insert = _fails(ro, f"INSERT INTO {name} VALUES (70)")
    selected = _rows(ro, name)
    record.check(
        f"driver_read_only_reconnect_{engine}",
        {
            "reconnected": int((before != after) == (engine == "postgresql")),
            "still_read_only_prop": int(ro.read_only),
            "insert_rejected": int(insert is not None),
            "select_rows": len(selected),
            "rw_rows_after": len(_rows(rw, name)),
        },
        {
            "reconnected": ("==", 1),
            "still_read_only_prop": ("==", 1),
            "insert_rejected": ("==", 1),
            "select_rows": ("==", 2),
            "rw_rows_after": ("==", 2),
        },
    )


PG_SINGLE = [
    "VACUUM {t}",
    "CREATE INDEX CONCURRENTLY eval_safety_ix ON {t} (id)",
    "DROP INDEX CONCURRENTLY eval_safety_ix",
    "CREATE DATABASE eval_safety_db",
    "DROP DATABASE eval_safety_db",
    "DISCARD ALL",
    "CREATE FUNCTION eval_safety_fn() RETURNS int LANGUAGE plpgsql "
    "AS $$ BEGIN PERFORM 1; RETURN 1; END $$",
    "DO $$ BEGIN PERFORM 1; PERFORM 2; END $$",
    "DROP FUNCTION eval_safety_fn()",
]
MY_SINGLE = [
    "CREATE PROCEDURE eval_safety_proc() BEGIN SELECT 1; SELECT 2; END",
    "CALL eval_safety_proc()",
    "DROP PROCEDURE eval_safety_proc",
]


@pytest.mark.parametrize("engine", ENGINES)
def test_special_single_statements_still_run(engine, table, record):
    name = "eval_safety_special"
    d = table(engine, name)
    texts = PG_SINGLE if engine == "postgresql" else MY_SINGLE
    ran, errors = 0, []
    for text in texts:
        try:
            _run(d, text.format(t=name))
            ran += 1
        except QueryError as exc:
            errors.append(f"{text[:30]}: {exc}")
    record.check(
        f"driver_special_statements_{engine}",
        {"ran": ran, "errors": len(errors), "alive": int(_rows(d, name) == [(1,), (2,)])},
        {"ran": ("==", len(texts)), "errors": ("==", 0), "alive": ("==", 1)},
    )
