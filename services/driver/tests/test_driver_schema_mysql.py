# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del snapshot de esquema en MySQL/MariaDB: mapeo de filas de information_schema.
from driver_fakes import PASSWORD, FakeMySqlServer, Result, make_conn
from driver_schema_rows import mysql_script
from tdb_contracts import (
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaSnapshot,
    TableSchema,
)
from tdb_driver import open_driver


def drv_for(engine="mysql", info=None):
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    if info:
        drv._raw.get_server_info = lambda: info
    return srv, drv


def snap(drv, *a):
    return drv.schema_snapshot(*a)


def test_mapea_pk_compuesta_indices_y_fk_compuesta():
    srv, drv = drv_for()
    db = "app"
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(db,)]))
    srv.on(drv.SQL_SCHEMA_TABLES, Result(rows=[("orders",), ("items",)]))
    srv.on(
        drv.SQL_SCHEMA_COLUMNS,
        Result(
            rows=[
                ("items", "order_id", 1, "int unsigned", "NO", None, "", None),
                ("items", "line", 2, "smallint", "NO", None, "", None),
                ("items", "sku", 3, "varchar(120)", "YES", None, "", None),
                ("orders", "id", 1, "bigint", "NO", None, "auto_increment", None),
                (
                    "orders",
                    "touched",
                    2,
                    "timestamp",
                    "NO",
                    "CURRENT_TIMESTAMP",
                    "DEFAULT_GENERATED on update CURRENT_TIMESTAMP",
                    None,
                ),
                ("orders", "total", 3, "decimal(10,2)", "NO", "0.00", "", None),
                ("orders", "dbl", 4, "int", "YES", None, "VIRTUAL GENERATED", "`total` * 2"),
                ("orders", "st", 5, "int", "YES", None, "STORED GENERATED", "`total` + 1"),
                ("some_view", "x", 1, "int", "YES", None, "", None),
            ]
        ),
    )
    srv.on(
        drv.SQL_SCHEMA_INDEXES,
        Result(
            rows=[
                ("items", "PRIMARY", 0, 2, "line", None),
                ("items", "PRIMARY", 0, 1, "order_id", None),
                ("items", "ix_sku_line", 1, 2, "line", None),
                ("items", "ix_sku_line", 1, 1, "sku", None),
                ("items", "uq_sku", 0, 1, "sku", None),
                ("items", "ix_fn", 1, 1, None, "lower(`sku`)"),
                ("orders", "PRIMARY", 0, 1, "id", None),
            ]
        ),
    )
    srv.on(
        drv.SQL_SCHEMA_FKS,
        Result(
            rows=[
                ("items", "fk_o", 2, "line", "app", "orders", "id2", "CASCADE", "RESTRICT"),
                ("items", "fk_o", 1, "order_id", "app", "orders", "id", "CASCADE", "RESTRICT"),
                ("items", "fk_x", 1, "sku", "otra", "cat", "sku", "SET NULL", "NO ACTION"),
            ]
        ),
    )
    got = snap(drv, db)
    assert got == SchemaSnapshot(
        Engine.MYSQL,
        "app",
        (
            TableSchema(
                "items",
                (
                    ColumnSchema("order_id", "int unsigned", False),
                    ColumnSchema("line", "smallint", False),
                    ColumnSchema("sku", "varchar(120)", True),
                ),
                ("order_id", "line"),
                (
                    IndexSchema("ix_fn", ("(lower(`sku`))",), False),
                    IndexSchema("ix_sku_line", ("sku", "line"), False),
                    IndexSchema("uq_sku", ("sku",), True),
                ),
                (
                    ForeignKeySchema(
                        "fk_o", ("order_id", "line"), "orders", ("id", "id2"), "CASCADE", "RESTRICT"
                    ),
                    ForeignKeySchema(
                        "fk_x", ("sku",), "otra.cat", ("sku",), "SET NULL", "NO ACTION"
                    ),
                ),
            ),
            TableSchema(
                "orders",
                (
                    ColumnSchema("id", "bigint", False, None, "auto_increment"),
                    ColumnSchema(
                        "touched",
                        "timestamp",
                        False,
                        "CURRENT_TIMESTAMP",
                        "DEFAULT_GENERATED on update CURRENT_TIMESTAMP",
                    ),
                    ColumnSchema("total", "decimal(10,2)", False, "0.00"),
                    ColumnSchema("dbl", "int", True, "`total` * 2", "generated"),
                    ColumnSchema("st", "int", True, "`total` + 1", "generated stored"),
                ),
                ("id",),
            ),
        ),
    )


def test_excluye_vistas_aunque_sus_columnas_lleguen():
    srv, drv = drv_for()
    mysql_script(srv, drv, "app", [TableSchema("t", (ColumnSchema("a", "int"),))], views=("v1",))
    assert [t.name for t in snap(drv).tables] == ["t"]


def test_default_vacio_y_cero_no_son_none():
    srv, drv = drv_for()
    t = TableSchema(
        "t", (ColumnSchema("a", "varchar(5)", False, ""), ColumnSchema("b", "int", False, "0"))
    )
    mysql_script(srv, drv, "app", [t])
    assert snap(drv).tables[0].columns == t.columns


def test_mariadb_usa_consulta_sin_expression_y_normaliza_null():
    srv, drv = drv_for("mariadb", "10.11.6-MariaDB")
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("app",)]))
    srv.on(drv.SQL_SCHEMA_TABLES, Result(rows=[("t",)]))
    srv.on(
        drv.SQL_SCHEMA_COLUMNS,
        Result(
            rows=[
                ("t", "a", 1, "int(11)", "YES", "NULL", "", None),
                ("t", "b", 2, "varchar(5)", "YES", "'NULL'", "", None),
                ("t", "c", 3, "int(11)", "NO", None, "", None),
                ("t", "d", 4, "int(11)", "YES", None, "VIRTUAL GENERATED", "`c` + 1"),
            ]
        ),
    )
    srv.on(drv.SQL_SCHEMA_INDEXES_NO_EXPR, Result(rows=[("t", "ix", 1, 1, "a", None)]))
    got = snap(drv)
    assert got.engine is Engine.MARIADB
    cols = got.tables[0].columns
    assert [c.default for c in cols] == [None, "'NULL'", None, "`c` + 1"]
    assert got.tables[0].indexes == (IndexSchema("ix", ("a",), False),)
    sent = [q for q in srv.queries() if "statistics" in q]
    assert sent == [drv.SQL_SCHEMA_INDEXES_NO_EXPR]


def test_mysql_usa_consulta_con_expression():
    srv, drv = drv_for()
    mysql_script(srv, drv, "app", [])
    snap(drv)
    assert drv.SQL_SCHEMA_INDEXES in srv.queries()
    assert drv.SQL_SCHEMA_INDEXES_NO_EXPR not in srv.queries()


def test_tabla_sin_filas_de_columnas_sale_vacia_no_se_pierde():
    srv, drv = drv_for()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("app",)]))
    srv.on(drv.SQL_SCHEMA_TABLES, Result(rows=[("solo",)]))
    assert snap(drv).tables == (TableSchema("solo", ()),)


def test_bytes_del_servidor_se_decodifican():
    srv, drv = drv_for()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[(b"app",)]))
    srv.on(drv.SQL_SCHEMA_TABLES, Result(rows=[(b"t",)]))
    srv.on(drv.SQL_SCHEMA_COLUMNS, Result(rows=[(b"t", b"a", 1, b"int", b"YES", None, b"", None)]))
    got = snap(drv)
    assert got.database == "app"
    assert got.tables[0].columns == (ColumnSchema("a", "int", True),)


def test_round_trip_con_el_contrato():
    srv, drv = drv_for()
    t = TableSchema(
        "t",
        (ColumnSchema("a", "int", False, "0", "auto_increment"), ColumnSchema("b", "text")),
        ("a",),
        (IndexSchema("ix", ("b", "a"), True),),
        (ForeignKeySchema("fk", ("a",), "o.u", ("id",), "CASCADE", "NO ACTION"),),
    )
    mysql_script(srv, drv, "app", [t])
    got = snap(drv)
    assert SchemaSnapshot.from_dict(got.to_dict()) == got
