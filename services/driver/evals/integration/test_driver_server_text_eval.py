# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de `json`, `jsonb` y arreglos en PostgreSQL real: la celda es `col::text` y se puede usar.
# ruff: noqa: S608
import pytest

pytest.importorskip("tdb_driver")
import psycopg  # noqa: E402
from tdb_contracts import (  # noqa: E402
    ArrayText,
    ChangeSet,
    EditKind,
    Engine,
    JsonText,
    RowChange,
    ServerText,
    Statement,
)
from tdb_driver import render_changes, render_filter, to_stable  # noqa: E402
from tdb_driver.pg_loaders import _IntervalText  # noqa: E402

pytestmark = pytest.mark.eval

SCHEMA = "eval_driver_server_text"
TABLE = f"{SCHEMA}.t"
LONG = "12345678901234567890.123"
COLUMNS = {
    "j": ("json", JsonText, """'{"a":\n 1}'"""),
    "jb": ("jsonb", JsonText, f"""'{{"n": {LONG}}}'"""),
    "jbs": ("jsonb", JsonText, """'"abc"'"""),
    "d": (f"{SCHEMA}.doc", JsonText, "'[1]'"),
    "ta": ("text[]", ArrayText, r"""ARRAY['x', NULL, 'a,b', 'q"q', 'b\s', 'NULL', 'ñ']"""),
    "ia": ("int[]", ArrayText, "'{1,2}'"),
    "n2": ("int[]", ArrayText, "'{{1,2},{3,4}}'"),
    "na": ("numeric(10,2)[]", ArrayText, "'{1.50,NULL}'"),
    "va": ("varchar(5)[]", ArrayText, "'{ab}'"),
    "iv": ("interval[]", ArrayText, "ARRAY['1 year 2 mons'::interval]"),
    "ba": ("box[]", ArrayText, "ARRAY['(1,1),(0,0)'::box, '(2,2),(1,1)'::box]"),
    "jba": ("jsonb[]", ArrayText, """ARRAY['{"k":2}'::jsonb, 'null'::jsonb]"""),
    "bya": ("bytea[]", ArrayText, r"ARRAY['\x01ff'::bytea]"),
    "tsa": ("timestamptz[]", ArrayText, "ARRAY['2020-01-02 03:04:05+00'::timestamptz]"),
    "lb": ("int[]", ArrayText, "'[0:1]={7,8}'"),
    # Ya llegaban como texto: no cambian.
    "ea": (f"{SCHEMA}.color[]", str, "'{a,b}'"),
    "da": (f"{SCHEMA}.doc[]", str, "ARRAY['[1]'::jsonb]"),
}
NAMES = list(COLUMNS)
SELECT = f"SELECT {', '.join(NAMES)} FROM {TABLE}"
WITH_TEXT = f"{', '.join(NAMES)}, {', '.join(f'{n}::text' for n in NAMES)}"


def _run(driver, sql, fetch_size=1):
    """Pagina de a una fila: DECLARE y varios FETCH en los SELECT."""
    cur = driver.execute(Statement(sql), fetch_size=fetch_size)
    rows, columns = [], cur.columns
    while True:
        page = cur.fetch()
        rows.extend(page.rows)
        if not page.has_more:
            cur.close()
            return columns, rows


def _exact(rows):
    """Celdas con el texto de `col::text` y la clase esperada (None sigue siendo None)."""
    n = len(NAMES)
    good = 0
    for row in rows:
        values, texts = row[-2 * n : -n], row[-n:]
        for name, value, text in zip(NAMES, values, texts, strict=True):
            kind = type(None) if text is None else COLUMNS[name][1]
            good += type(value) is kind and (value is None or str(value) == str(text))
    return good


def _nested(row):
    return [v.nested() if isinstance(v, ServerText) else v for v in row]


@pytest.mark.parametrize("engine", ["postgresql"])
def test_driver_server_text_keeps_server_output(engine, driver_factory, record):
    from tdb_evals_plugin import DB_NAME, DB_PASSWORD

    env = driver_factory(engine)
    d = env.driver
    cells = 2 * len(NAMES)
    d.execute(Statement(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
    d.execute(Statement(f"CREATE SCHEMA {SCHEMA}"))
    try:
        d.execute(Statement(f"CREATE TYPE {SCHEMA}.color AS ENUM ('a', 'b')"))
        d.execute(Statement(f"CREATE DOMAIN {SCHEMA}.doc AS jsonb"))
        ddl = ", ".join(f"{name} {spec[0]}" for name, spec in COLUMNS.items())
        d.execute(Statement(f"CREATE TABLE {TABLE} (id int PRIMARY KEY, {ddl})"))
        values = ", ".join(spec[2] for spec in COLUMNS.values())
        d.execute(Statement(f"INSERT INTO {TABLE} VALUES (1, {values})"))
        d.execute(Statement(f"INSERT INTO {TABLE} (id) VALUES (2)"))
        # Mismo valor como float, distinto como numeric: el filtro no debe traerlo.
        d.execute(
            Statement(f"""INSERT INTO {TABLE} (id, jb) VALUES (3, '{{"n": {LONG[:-1]}4}}')""")
        )
        query = f"SELECT {WITH_TEXT} FROM {TABLE} WHERE id < 3 ORDER BY id"
        columns, rows = _run(d, query)
        returned = _run(d, f"UPDATE {TABLE} SET id = id WHERE id = 1 RETURNING {WITH_TEXT}")[1]
        first = dict(zip(NAMES, rows[0], strict=False))
        types = {c.name: c.type_name for c in columns[: len(NAMES)]}

        host, port = env.endpoint
        with psycopg.connect(
            host=host,
            port=port,
            user=env.conn.user,
            password=DB_PASSWORD,
            dbname=DB_NAME,
            connect_timeout=10,
            autocommit=True,
        ) as plain:
            plain.adapters.register_loader("interval", _IntervalText)
            before = to_stable(plain.execute(f"{SELECT} WHERE id = 1").fetchone())

        found = {}
        for name in ("j", "jb", "jbs", "d"):
            where = render_filter(Engine.POSTGRESQL, name, [first[name]], column_type=types[name])
            found[name] = [
                r[0] for r in _run(d, f"SELECT id FROM {TABLE} WHERE {where} ORDER BY id")[1]
            ]

        # El texto leído se vuelve a escribir: edición parametrizada y literales mostrados.
        edit = {name: str(first[name]) for name in NAMES}
        change = ChangeSet("t", SCHEMA, [RowChange(EditKind.UPDATE, {"id": 2}, edit)])
        applied = d.apply_changes(change)
        edited = _run(d, f"SELECT {WITH_TEXT} FROM {TABLE} WHERE id = 2")[1]
        insert = ChangeSet("t", SCHEMA, [RowChange(EditKind.INSERT, {}, {"id": 4, **edit})])
        d.execute(Statement(render_changes(Engine.POSTGRESQL, insert)[0]))
        inserted = _run(d, f"SELECT {WITH_TEXT} FROM {TABLE} WHERE id = 4")[1]
        same_as_first = sum(
            [str(v) for v in other[0]] == [str(v) for v in rows[0]] for other in (edited, inserted)
        )
        key = d.table_info("t", SCHEMA).primary_key

        # Los tipos de usuario salen con su nombre, no con su oid, también en transacción.
        enum = f"{SCHEMA}.color"
        enum_sql = f"SELECT 'a'::{enum} AS e, ea FROM {TABLE} WHERE id = 1"
        d.begin()
        in_tx = [c.type_name for c in _run(d, enum_sql)[0]]
        tx_alive = int(d.in_transaction and _run(d, "SELECT 1")[1] == [(1,)])
        d.rollback()
        enum_names = int(in_tx == [enum, f"{enum}[]"] and types["ea"] == f"{enum}[]")

        d.execute(Statement("SET client_encoding = 'SQL_ASCII'"))
        raw = _run(d, "SELECT ARRAY[chr(225)], to_jsonb(chr(225))")[1][0]
        sql_ascii_ok = int(_nested(raw) == [["0xc3a1"], "á"] and str(raw[0]) == "{á}")
        d.execute(Statement("RESET client_encoding"))

        d.use_database(DB_NAME)
        switched = _run(d, query)[1]
        reopened = _run(driver_factory(engine).driver, query)[1]
        d.close()

        record.check(
            f"driver_server_text_{engine}",
            {
                "exact_cells": _exact(rows),
                "returning_cells": _exact(returned),
                "nested_as_before": int(_nested(rows[0][: len(NAMES)]) == list(before)),
                "json_filters": sum(ids == [1] for ids in found.values()),
                "applied": applied,
                "roundtrips": same_as_first,
                "metadata_ok": int(key == ("id",)),
                "sql_ascii_ok": sql_ascii_ok,
                "enum_names": enum_names,
                "transaction_alive": tx_alive,
                "new_database_cells": _exact(switched),
                "reconnected_cells": _exact(reopened),
            },
            {
                "exact_cells": ("==", cells),
                "returning_cells": ("==", len(NAMES)),
                "nested_as_before": ("==", 1),
                "json_filters": ("==", 4),
                "applied": ("==", 1),
                "roundtrips": ("==", 2),
                "metadata_ok": ("==", 1),
                "sql_ascii_ok": ("==", 1),
                "enum_names": ("==", 1),
                "transaction_alive": ("==", 1),
                "new_database_cells": ("==", cells),
                "reconnected_cells": ("==", cells),
            },
        )
    finally:
        if d.ping():
            d.execute(Statement(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        else:
            driver_factory(engine).driver.execute(
                Statement(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
            )
