# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals del driver en los 3 motores reales por túnel ssh: SELECT, metadatos y transacciones.
# ruff: noqa: S608
import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb", "postgresql"]


def _rows(driver, sql, n=100):
    cur = driver.execute(Statement(sql))
    page = cur.fetch(n)
    cur.close()
    return page


@pytest.mark.parametrize("engine", ENGINES)
def test_select_exact_result(engine, driver_factory, record):
    d = driver_factory(engine).driver
    page = _rows(d, "SELECT 1 AS one, 'hola' AS saludo, 2.5 AS num")
    names = [c.name for c in page.columns]
    record.check(
        f"driver_select_{engine}",
        {
            "columns_ok": int(names == ["one", "saludo", "num"]),
            "rows": len(page.rows),
            "first_row_ok": int(page.rows[0][:2] == (1, "hola")),
            "has_more": int(page.has_more),
        },
        {
            "columns_ok": ("==", 1),
            "rows": ("==", 1),
            "first_row_ok": ("==", 1),
            "has_more": ("==", 0),
        },
    )


@pytest.mark.parametrize("engine", ENGINES)
def test_pagination_and_metadata_and_tx(engine, driver_factory, record):
    d = driver_factory(engine).driver
    table = "eval_driver_tx"
    d.execute(Statement(f"DROP TABLE IF EXISTS {table}"))
    d.execute(Statement(f"CREATE TABLE {table} (id INT PRIMARY KEY, nombre VARCHAR(20))"))
    try:
        assert "tdb_eval" in d.list_databases()
        assert table in d.list_tables("tdb_eval" if engine != "postgresql" else None)
        cols = [c.name for c in d.describe(table)]

        d.begin()
        d.execute(Statement(f"INSERT INTO {table} VALUES (1, 'a'), (2, 'b'), (3, 'c')"))
        d.rollback()
        after_rollback = _rows(d, f"SELECT count(*) FROM {table}").rows[0][0]
        d.begin()
        d.execute(Statement(f"INSERT INTO {table} VALUES (1, 'a'), (2, 'b'), (3, 'c')"))
        d.commit()
        after_commit = _rows(d, f"SELECT count(*) FROM {table}").rows[0][0]

        cur = d.execute(Statement(f"SELECT id FROM {table} ORDER BY id"))
        first = cur.fetch(2)
        second = cur.fetch(2)
        cur.close()
        record.check(
            f"driver_meta_tx_{engine}",
            {
                "describe_ok": int(cols == ["id", "nombre"]),
                "rollback_rows": after_rollback,
                "commit_rows": after_commit,
                "page1": len(first.rows),
                "page1_more": int(first.has_more),
                "page2": len(second.rows),
                "page2_more": int(second.has_more),
            },
            {
                "describe_ok": ("==", 1),
                "rollback_rows": ("==", 0),
                "commit_rows": ("==", 3),
                "page1": ("==", 2),
                "page1_more": ("==", 1),
                "page2": ("==", 1),
                "page2_more": ("==", 0),
            },
        )
    finally:
        d.execute(Statement(f"DROP TABLE IF EXISTS {table}"))


@pytest.mark.parametrize("engine", ENGINES)
def test_select_inside_user_transaction_keeps_it_open(engine, driver_factory, record):
    d = driver_factory(engine).driver
    table = "eval_driver_txsel"
    d.execute(Statement(f"DROP TABLE IF EXISTS {table}"))
    d.execute(Statement(f"CREATE TABLE {table} (id INT PRIMARY KEY)"))
    try:
        d.begin()
        d.execute(Statement(f"INSERT INTO {table} VALUES (1), (2), (3), (4), (5)"))
        full = d.execute(Statement(f"SELECT id FROM {table} ORDER BY id"))
        full_rows = len(full.fetch(1000).rows)
        full.close()
        partial = d.execute(Statement(f"SELECT id FROM {table} ORDER BY id"), fetch_size=2)
        partial.fetch(2)
        partial.close()
        still_open = int(d.in_transaction)
        d.rollback()
        after_rollback = _rows(d, f"SELECT count(*) FROM {table}").rows[0][0]
        record.check(
            f"driver_select_in_tx_{engine}",
            {
                "full_rows": full_rows,
                "still_in_tx": still_open,
                "rows_after_rollback": after_rollback,
            },
            {
                "full_rows": ("==", 5),
                "still_in_tx": ("==", 1),
                "rows_after_rollback": ("==", 0),
            },
        )
    finally:
        d.execute(Statement(f"DROP TABLE IF EXISTS {table}"))
