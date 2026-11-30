# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval del `interval` en PostgreSQL real: la celda es `col::text` y la edición lo conserva.
# ruff: noqa: S608
import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import ChangeSet, EditKind, Engine, RowChange, Statement  # noqa: E402
from tdb_driver import render_changes  # noqa: E402

pytestmark = pytest.mark.eval

TABLE = "eval_driver_interval"
ROWS = [
    "1, '1 year 2 mons', '{\"1 year 2 mons\",\"-3 days\",NULL}'",
    "2, '-1 years -2 mons +3 days -04:05:06.789', '{{\"1 mon\"},{\"30 days\"}}'",
    "3, '00:00:00.000001', '{}'",
    "4, '-178000000 years', NULL",
    "5, NULL, NULL",
]


def _read(driver, fetch_size=2):
    """Pagina con el cursor del servidor (DECLARE y varios FETCH)."""
    cur = driver.execute(
        Statement(f"SELECT id, iv, iv::text, ivs, ivs::text FROM {TABLE} ORDER BY id"),
        fetch_size=fetch_size,
    )
    rows = []
    while True:
        page = cur.fetch()
        rows.extend(page.rows)
        if not page.has_more:
            cur.close()
            return rows


def _matches(rows):
    return sum(r[1] == r[2] and r[3] == r[4] for r in rows)


@pytest.mark.parametrize("engine", ["postgresql"])
def test_driver_interval_text(engine, driver_factory, record):
    d = driver_factory(engine).driver
    d.execute(Statement(f"DROP TABLE IF EXISTS {TABLE}"))
    d.execute(Statement(f"CREATE TABLE {TABLE} (id int PRIMARY KEY, iv interval, ivs interval[])"))
    try:
        for row in ROWS:
            d.execute(Statement(f"INSERT INTO {TABLE} VALUES ({row})"))
        rows = _read(d)

        # Cursor normal (sin DECLARE): RETURNING.
        returned = (
            d.execute(Statement(f"UPDATE {TABLE} SET iv = iv RETURNING id, iv, iv::text"))
            .fetch(10)
            .rows
        )

        # Ida y vuelta: el texto leído de la fila 1 se escribe en la fila 5.
        change = ChangeSet(TABLE, None, [RowChange(EditKind.UPDATE, {"id": 5}, {"iv": rows[0][1]})])
        preview = render_changes(Engine.POSTGRESQL, change)[0]
        applied = d.apply_changes(change)
        after_apply = _read(d)[4][2]
        d.execute(Statement(f"UPDATE {TABLE} SET iv = NULL WHERE id = 5"))
        d.execute(Statement(preview))
        after_preview = _read(d)[4][2]

        # Otro IntervalStyle y una conexión nueva (use_database).
        styles_ok = 0
        for style in ("postgres_verbose", "sql_standard", "iso_8601"):
            d.execute(Statement(f"SET intervalstyle = '{style}'"))
            styled = _read(d)
            edit = ChangeSet(
                TABLE, None, [RowChange(EditKind.UPDATE, {"id": 5}, {"iv": styled[1][1]})]
            )
            d.apply_changes(edit)
            same = d.execute(
                Statement(
                    f"SELECT count(*) FROM {TABLE} a, {TABLE} b "
                    "WHERE a.id = 2 AND b.id = 5 AND a.iv::text = b.iv::text"
                )
            ).fetch()
            styles_ok += int(_matches(styled) == len(ROWS) and same.rows[0][0] == 1)
        d.use_database("tdb_eval")
        d.execute(Statement(f"UPDATE {TABLE} SET iv = NULL WHERE id = 5"))
        switched = _read(d)

        record.check(
            f"driver_interval_{engine}",
            {
                "rows_equal_server_text": _matches(rows),
                "first_value_ok": int(rows[0][1] == "1 year 2 mons"),
                "array_ok": int(
                    rows[0][3] == '{"1 year 2 mons","-3 days",NULL}'
                    and rows[0][3].nested() == ["1 year 2 mons", "-3 days", None]
                ),
                "null_ok": int(rows[4][1] is None and rows[4][3] is None),
                "returning_equal": sum(r[1] == r[2] for r in returned),
                "applied": applied,
                "apply_roundtrip_ok": int(after_apply == "1 year 2 mons"),
                "preview_roundtrip_ok": int(after_preview == "1 year 2 mons"),
                "styles_ok": styles_ok,
                "new_connection_equal": _matches(switched),
            },
            {
                "rows_equal_server_text": ("==", 5),
                "first_value_ok": ("==", 1),
                "array_ok": ("==", 1),
                "null_ok": ("==", 1),
                "returning_equal": ("==", 5),
                "applied": ("==", 1),
                "apply_roundtrip_ok": ("==", 1),
                "preview_roundtrip_ok": ("==", 1),
                "styles_ok": ("==", 3),
                "new_connection_equal": ("==", 5),
            },
        )
    finally:
        d.execute(Statement(f"DROP TABLE IF EXISTS {TABLE}"))
