# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del snapshot de esquema en PostgreSQL: mapeo de filas de pg_catalog.
from driver_fakes import PASSWORD, FakePgServer, Result, make_conn
from driver_schema_rows import pg_script
from tdb_contracts import (
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaSnapshot,
    TableSchema,
)
from tdb_driver import open_driver


def drv_for():
    srv = FakePgServer()
    return srv, open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)


def test_mapea_pk_compuesta_indices_identidad_y_fk_compuesta():
    srv, drv = drv_for()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("public",)]))
    srv.on(
        drv.SQL_SCHEMA_COLUMNS,
        Result(
            rows=[
                ("orders", "id", 1, "bigint", True, None, "a", ""),
                (
                    "orders",
                    "note",
                    2,
                    "character varying(120)",
                    False,
                    "'x'::character varying",
                    "",
                    "",
                ),
                ("orders", "ts", 3, "timestamp without time zone", False, "now()", "", ""),
                ("orders", "gen", 4, "integer", False, "(id * 2)", "", "s"),
                ("items", "order_id", 1, "integer", True, None, "", ""),
                ("items", "line", 2, "integer", True, None, "d", ""),
                ("items", "n", 3, "numeric(10,2)", False, "0", "", ""),
                ("empty", None, None, None, None, None, None, None),
            ]
        ),
    )
    srv.on(
        drv.SQL_SCHEMA_INDEXES,
        Result(
            rows=[
                ("items", "ix_n_line", False, 2, "line"),
                ("items", "ix_n_line", False, 1, "n"),
                ("items", "uq_n", True, 1, "n"),
                ("items", "ix_fn", False, 1, "(lower(n::text))"),
            ]
        ),
    )
    srv.on(
        drv.SQL_SCHEMA_PKS,
        Result(rows=[("items", 2, "line"), ("items", 1, "order_id"), ("orders", 1, "id")]),
    )
    srv.on(
        drv.SQL_SCHEMA_FKS,
        Result(
            rows=[
                ("items", "fk_o", 2, "line", "public", "orders", "id2", "c", "r"),
                ("items", "fk_o", 1, "order_id", "public", "orders", "id", "c", "r"),
                ("items", "fk_x", 1, "n", "otro", "cat", "n", "n", "a"),
                ("items", "fk_d", 1, "n", "public", "orders", "id", "d", "a"),
            ]
        ),
    )
    got = drv.schema_snapshot()
    assert got == SchemaSnapshot(
        Engine.POSTGRESQL,
        "public",
        (
            TableSchema("empty", ()),
            TableSchema(
                "items",
                (
                    ColumnSchema("order_id", "integer", False),
                    ColumnSchema("line", "integer", False, None, "identity by default"),
                    ColumnSchema("n", "numeric(10,2)", True, "0"),
                ),
                ("order_id", "line"),
                (
                    IndexSchema("ix_fn", ("(lower(n::text))",), False),
                    IndexSchema("ix_n_line", ("n", "line"), False),
                    IndexSchema("uq_n", ("n",), True),
                ),
                (
                    ForeignKeySchema("fk_d", ("n",), "orders", ("id",), "SET DEFAULT", "NO ACTION"),
                    ForeignKeySchema(
                        "fk_o", ("order_id", "line"), "orders", ("id", "id2"), "CASCADE", "RESTRICT"
                    ),
                    ForeignKeySchema("fk_x", ("n",), "otro.cat", ("n",), "SET NULL", "NO ACTION"),
                ),
            ),
            TableSchema(
                "orders",
                (
                    ColumnSchema("id", "bigint", False, None, "identity always"),
                    ColumnSchema("note", "character varying(120)", True, "'x'::character varying"),
                    ColumnSchema("ts", "timestamp without time zone", True, "now()"),
                    ColumnSchema("gen", "integer", True, "(id * 2)", "generated stored"),
                ),
                ("id",),
            ),
        ),
    )


def test_los_parametros_son_el_esquema_resuelto_y_nunca_estan_en_el_sql():
    srv, drv = drv_for()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("mi_esq",)]))
    drv.schema_snapshot("MI_ESQ")
    by_sql = {q: a for _, q, a in srv.log}
    assert by_sql[drv.SQL_SCHEMA_NAME] == ("MI_ESQ",)
    for sql in (
        drv.SQL_SCHEMA_COLUMNS,
        drv.SQL_SCHEMA_INDEXES,
        drv.SQL_SCHEMA_PKS,
        drv.SQL_SCHEMA_FKS,
    ):
        assert by_sql[sql] == ("mi_esq",)


def test_round_trip_con_el_contrato():
    srv, drv = drv_for()
    t = TableSchema(
        "t",
        (ColumnSchema("a", "integer", False, None, "identity always"),),
        ("a",),
        (IndexSchema("ix", ("a",), True),),
        (ForeignKeySchema("fk", ("a",), "o.u", ("id",), "CASCADE", "NO ACTION"),),
    )
    pg_script(srv, drv, "public", [t])
    got = drv.schema_snapshot()
    assert SchemaSnapshot.from_dict(got.to_dict()) == got


def test_none_usa_current_schema_en_el_sql():
    srv, drv = drv_for()
    assert "current_schema()" in drv.SQL_SCHEMA_NAME
