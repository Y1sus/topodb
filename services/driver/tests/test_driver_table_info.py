# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de table_info y table_ddl en los 4 motores: consultas acotadas, vistas, errores, nombres.
import json

import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn
from driver_mongo_fakes import FakeMongoServer
from tdb_contracts import Engine, Statement
from tdb_driver import ConnectionLost, DriverClosed, QueryError, TableDetail, open_driver

HOSTILE = "t`\"%s;'\\ñ\n"


def my(engine="mysql", info=None):
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    if info:
        drv._raw.get_server_info = lambda: info
    return srv, drv


def script_my(srv, drv, name="orders", kind="BASE TABLE", mariadb=False):
    srv.on(drv.SQL_TABLE_NAME, Result(rows=[("app", name, kind)]))
    srv.on(
        drv.SQL_TABLE_COLUMNS,
        Result(
            rows=[
                (name, "id", 1, "bigint", "NO", None, "auto_increment", None),
                (name, "note", 2, "varchar(20)", "YES", "x", "", None),
            ]
        ),
    )
    index_sql = drv.SQL_TABLE_INDEXES_NO_EXPR if mariadb else drv.SQL_TABLE_INDEXES
    srv.on(
        index_sql,
        Result(
            rows=[
                (name, "PRIMARY", 0, 1, "id", None),
                (name, "ix_note", 1, 1, "note", None),
                (name, "uq_note", 0, 1, "note", None),
            ]
        ),
    )
    srv.on(
        drv.SQL_TABLE_FKS,
        Result(rows=[(name, "fk_p", 1, "id", "app", "parent", "id", "CASCADE", "RESTRICT")]),
    )


def test_mysql_table_info_mapea_columnas_pk_indices_y_fk():
    srv, drv = my()
    script_my(srv, drv)
    t = drv.table_info("orders")
    assert isinstance(t, TableDetail) and t.kind == "table" and not t.is_view
    assert [(c.name, c.type_name, c.nullable, c.default, c.extra) for c in t.columns] == [
        ("id", "bigint", False, None, "auto_increment"),
        ("note", "varchar(20)", True, "x", ""),
    ]
    assert t.primary_key == ("id",)
    assert [(i.name, i.columns, i.unique) for i in t.indexes] == [
        ("ix_note", ("note",), False),
        ("uq_note", ("note",), True),
    ]
    assert [(f.name, f.ref_table, f.on_delete) for f in t.foreign_keys] == [
        ("fk_p", "parent", "CASCADE")
    ]


def test_mysql_table_info_hace_cuatro_consultas_acotadas_con_parametros():
    srv, drv = my()
    script_my(srv, drv)
    drv.table_info("orders", "app")
    log = [(q, a) for _, q, a in srv.log if "information_schema" in q]
    assert len(log) == 4
    assert log[0][1] == ("app", "orders") and all(a == ("app", "orders") for _, a in log[1:])
    assert all("table_name = %s" in q or "k.table_name = %s" in q for q, _ in log)


def test_mysql_table_info_vista_y_tabla_inexistente():
    srv, drv = my()
    script_my(srv, drv, "v1", kind="VIEW")
    t = drv.table_info("v1")
    assert t.is_view and t.kind == "view"
    srv.on(drv.SQL_TABLE_NAME, Result(rows=[]))
    with pytest.raises(QueryError, match="no existe"):
        drv.table_info("nada")


def test_mariadb_usa_la_consulta_de_indices_sin_expresion():
    srv, drv = my("mariadb", info="10.11.2-MariaDB")
    script_my(srv, drv, mariadb=True)
    assert drv.table_info("orders").primary_key == ("id",)
    assert any(q == drv.SQL_TABLE_INDEXES_NO_EXPR for _, q, _ in srv.log)


def test_mysql_show_create_table_cita_y_no_interpola_parametros():
    srv, drv = my()
    quoted = "`t``\"%s;'\\ñ\n`"
    srv.on(f"SHOW CREATE TABLE {quoted}", Result(rows=[(HOSTILE, "CREATE TABLE ...")]))
    assert drv.table_ddl(HOSTILE) == "CREATE TABLE ..."
    (entry,) = [e for e in srv.log if e[1].startswith("SHOW CREATE")]
    assert entry[2] is None, "con () PyMySQL haría query % () y rompería un nombre con %s"


def test_mysql_show_create_table_con_base_y_sin_resultado():
    srv, drv = my()
    srv.on("SHOW CREATE TABLE `d`.`t`", Result(rows=[("t", "CREATE TABLE t (...)")]))
    assert drv.table_ddl("t", "d").startswith("CREATE TABLE")
    srv.on("SHOW CREATE TABLE `d`.`z`", Result(rows=[]))
    with pytest.raises(QueryError, match="no existe"):
        drv.table_ddl("z", "d")


@pytest.mark.parametrize("bad", ["", "a\x00b", "x" * 129, "\ud800", None, 5])
def test_nombres_invalidos_lanzan_value_error_sin_tocar_el_servidor(bad):
    srv, drv = my()
    n = len(srv.log)
    for call in (drv.table_info, drv.table_ddl):
        with pytest.raises(ValueError):
            call(bad)
        if bad is not None:
            with pytest.raises(ValueError):
                call("ok", bad)
    assert len(srv.log) == n


def test_nombre_de_128_caracteres_es_valido():
    srv, drv = my()
    srv.on(drv.SQL_TABLE_NAME, Result(rows=[]))
    with pytest.raises(QueryError):
        drv.table_info("x" * 128)


def test_table_info_cierra_el_cursor_activo_y_respeta_cierre_y_perdida():
    srv, drv = my()
    script_my(srv, drv)
    srv.on("SELECT 1", Result([("a", 3, "int")], [(1,), (2,)]))
    cur = drv.execute(Statement("SELECT 1"), fetch_size=1)
    drv.table_info("orders")
    assert cur.closed
    drv.close()
    with pytest.raises(DriverClosed):
        drv.table_info("orders")
    with pytest.raises(DriverClosed):
        drv.table_ddl("orders")


def test_mysql_conexion_perdida_se_traduce():
    srv, drv = my()
    srv.on(drv.SQL_TABLE_NAME, OSError("tunel caido " + PASSWORD))
    with pytest.raises(ConnectionLost) as e:
        drv.table_info("orders")
    assert PASSWORD not in str(e.value)


# ---- PostgreSQL ----------------------------------------------------------------------------


def pg():
    srv = FakePgServer()
    return srv, open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)


def script_pg(srv, drv, kind="r", name="orders"):
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("public",)]))
    srv.on(
        drv.SQL_TABLE_COLUMNS,
        Result(
            rows=[
                (name, "id", 1, "bigint", True, None, "d", "", kind),
                (
                    name,
                    "note",
                    2,
                    "character varying(20)",
                    False,
                    "'x'::character varying",
                    "",
                    "",
                    kind,
                ),
                (name, "dbl", 3, "integer", False, "(id * 2)", "", "s", kind),
            ]
        ),
    )
    srv.on(
        drv.SQL_TABLE_INDEXES,
        Result(rows=[(name, "ix_n", False, 1, "note"), (name, "ix_e", True, 1, "(lower(note))")]),
    )
    srv.on(drv.SQL_TABLE_PKS, Result(rows=[(name, 1, "id")]))
    srv.on(
        drv.SQL_TABLE_FKS,
        Result(rows=[(name, "fk_p", 1, "id", "otro", "parent", "id", "c", "a")]),
    )


def test_pg_table_info_mapea_y_acota_por_tabla():
    srv, drv = pg()
    script_pg(srv, drv)
    t = drv.table_info("orders", "public")
    assert t.kind == "table" and t.primary_key == ("id",)
    assert [c.name for c in t.columns] == ["id", "note", "dbl"]
    assert t.columns[0].extra == "identity by default" and t.columns[2].extra == "generated stored"
    assert [(i.name, i.columns, i.unique) for i in t.indexes] == [
        ("ix_e", ("(lower(note))",), True),
        ("ix_n", ("note",), False),
    ]
    assert t.foreign_keys[0].ref_table == "otro.parent"
    meta = [(q, a) for _, q, a in srv.log if "pg_" in q]
    assert len(meta) == 5
    assert all(a == ("public", "orders") for _, a in meta[1:])


def test_pg_consultas_por_tabla_filtran_por_nombre_y_no_pierden_vistas():
    _, drv = pg()
    for sql in (drv.SQL_TABLE_INDEXES, drv.SQL_TABLE_PKS, drv.SQL_TABLE_FKS, drv.SQL_TABLE_COLUMNS):
        assert "relname = %s" in sql
    assert "'v'" in drv.SQL_TABLE_COLUMNS and "'m'" in drv.SQL_TABLE_COLUMNS


def test_pg_vista_y_vista_materializada():
    for rk, kind in (("v", "view"), ("m", "materialized view")):
        srv, drv = pg()
        script_pg(srv, drv, rk, "vw")
        t = drv.table_info("vw")
        assert t.kind == kind and t.is_view


def test_pg_inexistente_y_esquema_inexistente():
    srv, drv = pg()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("public",)]))
    srv.on(drv.SQL_TABLE_COLUMNS, Result(rows=[]))
    with pytest.raises(QueryError, match="no existe"):
        drv.table_info("nada")
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[]))
    with pytest.raises(QueryError, match="esquema"):
        drv.table_info("nada", "fantasma")


def test_pg_tabla_sin_columnas():
    srv, drv = pg()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("public",)]))
    srv.on(
        drv.SQL_TABLE_COLUMNS, Result(rows=[("e", None, None, None, None, None, None, None, "r")])
    )
    for q in (drv.SQL_TABLE_INDEXES, drv.SQL_TABLE_PKS, drv.SQL_TABLE_FKS):
        srv.on(q, Result(rows=[]))
    t = drv.table_info("e")
    assert t.columns == () and t.kind == "table"
    assert drv.table_ddl("e") == 'CREATE TABLE "public"."e" ();'


def test_pg_ddl_sintetizado_tiene_columnas_pk_indices_y_fk():
    srv, drv = pg()
    script_pg(srv, drv)
    ddl = drv.table_ddl("orders")
    assert ddl.startswith('CREATE TABLE "public"."orders" (')
    assert '"id" bigint GENERATED BY DEFAULT AS IDENTITY NOT NULL' in ddl
    assert "\"note\" character varying(20) DEFAULT 'x'::character varying" in ddl
    assert '"dbl" integer GENERATED ALWAYS AS ((id * 2)) STORED' in ddl
    assert 'PRIMARY KEY ("id")' in ddl
    assert 'CREATE INDEX "ix_n" ON "public"."orders" ("note");' in ddl
    assert 'CREATE UNIQUE INDEX "ix_e" ON "public"."orders" ((lower(note)));' in ddl
    assert (
        'ALTER TABLE "public"."orders" ADD CONSTRAINT "fk_p" FOREIGN KEY ("id") '
        'REFERENCES "otro"."parent" ("id") ON DELETE CASCADE;'
    ) in ddl


def test_pg_ddl_de_vista_usa_pg_get_viewdef():
    srv, drv = pg()
    script_pg(srv, drv, "m", "mv")
    srv.on(drv.SQL_VIEWDEF, Result(rows=[(" SELECT 1 AS a;\n",)]))
    assert drv.table_ddl("mv") == 'CREATE MATERIALIZED VIEW "public"."mv" AS\nSELECT 1 AS a;'
    srv2, drv2 = pg()
    script_pg(srv2, drv2, "v", "vw")
    srv2.on(drv2.SQL_VIEWDEF, Result(rows=[]))
    with pytest.raises(QueryError):
        drv2.table_ddl("vw")


def test_pg_ddl_con_nombres_hostiles_cita_todo():
    srv, drv = pg()
    srv.on(drv.SQL_SCHEMA_NAME, Result(rows=[("s",)]))
    srv.on(
        drv.SQL_TABLE_COLUMNS,
        Result(rows=[(HOSTILE, 'a"; DROP TABLE x;--', 1, "text", True, None, "", "", "r")]),
    )
    for q in (drv.SQL_TABLE_INDEXES, drv.SQL_TABLE_PKS, drv.SQL_TABLE_FKS):
        srv.on(q, Result(rows=[]))
    ddl = drv.table_ddl(HOSTILE)
    assert '"a""; DROP TABLE x;--" text NOT NULL' in ddl
    assert ddl.startswith('CREATE TABLE "s"."t`""%s;\'\\ñ\n" (')


# ---- MongoDB -------------------------------------------------------------------------------


def mongo():
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, database="app", connect_factory=srv.connect
    )
    srv.collections["app"] = [
        {"name": "u", "type": "collection", "options": {"capped": True, "size": 100}},
        {"name": "v", "type": "view", "options": {"viewOn": "u"}},
    ]
    srv.docs[("app", "u")] = [{"_id": 1, "z": 1, "a": "x"}, {"_id": 2, "z": 2}]
    srv.indexes[("app", "u")] = {
        "_id_": {"key": [("_id", 1)]},
        "z_1": {"key": [("z", 1)], "unique": True},
    }
    srv.results["list_indexes"] = [
        {"v": 2, "key": {"_id": 1}, "name": "_id_"},
        {"v": 2, "key": {"z": 1}, "name": "z_1", "unique": True},
    ]
    return srv, drv


def test_mongo_table_info_campos_por_muestreo_e_indices():
    srv, drv = mongo()
    t = drv.table_info("u")
    assert t.kind == "collection" and t.primary_key == ("_id",) and not t.is_view
    assert [c.name for c in t.columns] == ["_id", "a", "z"]
    assert [(i.name, i.columns, i.unique) for i in t.indexes] == [("z_1", ("z",), True)]
    kw = srv.names("find")[0][4]
    assert kw["limit"] == 100 and kw["max_time_ms"] > 0
    assert srv.names("list_collections")[0][4]["filter"] == {"name": "u"}


def test_mongo_vista_no_pide_indices_y_inexistente_falla():
    srv, drv = mongo()
    t = drv.table_info("v")
    assert t.is_view and t.kind == "view" and t.indexes == ()
    assert not srv.names("index_information")
    with pytest.raises(QueryError, match="no existe"):
        drv.table_info("fantasma")


def test_mongo_ddl_es_json_con_opciones_e_indices():
    _, drv = mongo()
    doc = json.loads(drv.table_ddl("u"))
    assert doc["database"] == "app" and doc["collection"] == "u" and doc["type"] == "collection"
    assert doc["options"] == {"capped": True, "size": 100}
    assert [i["name"] for i in doc["indexes"]] == ["_id_", "z_1"]
    view = json.loads(drv.table_ddl("v"))
    assert view["type"] == "view" and view["indexes"] == []


def test_mongo_base_invalida_es_value_error():
    _, drv = mongo()
    with pytest.raises(ValueError):
        drv.table_info("u", "a.b")
    assert drv.table_info("u", "app").name == "u"
    assert Engine.MONGODB


# ---- funciones puras -----------------------------------------------------------------------


def test_quote_mongo_roundtrip_con_el_interprete_del_driver():
    from tdb_driver import parse_mongo_plan, quote_mongo

    for name in ['a"b', "a\\b", "a\nb", "a\x7fb", " ", "ñ日本😀", "x.y", " "]:
        plan = parse_mongo_plan(f"db.getCollection({quote_mongo(name)}).find({{}})")
        assert plan.collection == name


def test_ddl_pg_expresion_vs_columna_con_parentesis_y_no_action():
    from tdb_contracts import ColumnSchema, ForeignKeySchema, IndexSchema
    from tdb_driver.ddl import pg_table_ddl

    t = TableDetail(
        "t",
        (ColumnSchema("(a)", "int"), ColumnSchema("b", "int")),
        (),
        (IndexSchema("i1", ("(a)", "(lower(b))")), IndexSchema("i2", ("b",), True)),
        (ForeignKeySchema("f", ("b",), "r", ("x",), "NO ACTION", "SET NULL"),),
    )
    ddl = pg_table_ddl("s", t)
    assert 'CREATE INDEX "i1" ON "s"."t" ("(a)", (lower(b)));' in ddl
    assert 'CREATE UNIQUE INDEX "i2"' in ddl
    assert 'REFERENCES "s"."r" ("x") ON UPDATE SET NULL;' in ddl and "ON DELETE" not in ddl
    assert "PRIMARY KEY" not in ddl


def test_check_table_name_acepta_unicode_y_128():
    from tdb_driver import check_table_name

    assert check_table_name("ñ" * 128) == "ñ" * 128
    with pytest.raises(ValueError):
        check_table_name("ñ" * 129)
