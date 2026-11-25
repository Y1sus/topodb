# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del driver MongoDB con pymongo falso: ejecución, paginación, read_only, errores, cancel.
import datetime as dt
import threading

import pytest
from bson import Decimal128, Int64, ObjectId
from driver_fakes import PASSWORD, make_conn
from driver_mongo_fakes import FakeMongoServer, result
from pymongo import ReturnDocument
from pymongo import errors as mongo_errors
from tdb_contracts import Engine, Statement
from tdb_driver import (
    ConnectError,
    ConnectionLost,
    DriverClosed,
    DriverError,
    MongoDriver,
    QueryCancelled,
    QueryError,
    StatementRejected,
    open_driver,
)

OID = ObjectId("507f1f77bcf86cd799439011")


def conn(**over):
    return make_conn("mongodb", port=27017, **over)


def new(read_only=False, database="app", server=None):
    srv = server or FakeMongoServer()
    drv = open_driver(
        conn(), PASSWORD, ("127.0.0.1", 40001), database=database,
        connect_factory=srv.connect, read_only=read_only,
    )  # fmt: skip
    return srv, drv


def run(drv, text, fetch_size=1000):
    cur = drv.execute(Statement(text), fetch_size=fetch_size)
    page = cur.fetch()
    cur.close()
    return page


def test_open_driver_despacha_mongodb_y_conecta_al_endpoint():
    srv, drv = new()
    assert isinstance(drv, MongoDriver)
    kw = srv.connect_kwargs[0]
    assert (kw["host"], kw["port"], kw["user"], kw["password"]) == (
        "127.0.0.1", 40001, "app", PASSWORD,
    )  # fmt: skip
    assert drv.server_info() == "MongoDB 8.0.0"
    assert Engine.MONGODB is conn().engine


def test_find_arma_los_argumentos_de_pymongo():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": 1, "a": 1}]
    run(
        drv,
        "db.u.find({a: 1}, {a: 1}).sort({a: -1}).skip(1).limit(5).hint({a: 1}).maxTimeMS(9)",
        50,
    )
    (_, db, coll, args, kw) = srv.names("find")[0]
    assert (db, coll) == ("app", "u")
    assert args == ({"a": 1}, {"a": 1})
    assert kw["sort"] == [("a", -1)] and kw["hint"] == [("a", 1)]
    assert (kw["skip"], kw["limit"], kw["max_time_ms"], kw["batch_size"]) == (1, 5, 9, 50)
    assert kw["comment"].startswith("tdb-")


def test_proyeccion_vacia_se_envia_como_none():
    srv, drv = new()
    run(drv, "db.u.find({}, {})")
    assert srv.names("find")[0][3][1] is None


def test_columnas_y_filas_con_tipos_bson_estables():
    srv, drv = new()
    srv.docs[("app", "u")] = [
        {
            "_id": OID, "n": 1, "big": Int64(5), "f": 1.5, "s": "x", "dec": Decimal128("1.50"),
            "d": dt.datetime(2024, 1, 2, tzinfo=dt.UTC), "obj": {"k": [1, {"z": OID}]},
            "arr": [1, 2], "nul": None, "bin": b"\x01\xff",
        },
        {"_id": ObjectId(), "extra": True},
    ]  # fmt: skip
    page = run(drv, "db.u.find()")
    names = [c.name for c in page.columns]
    assert names[0] == "_id" and set(names) == {
        "_id", "n", "big", "f", "s", "dec", "d", "obj", "arr", "nul", "bin", "extra",
    }  # fmt: skip
    row = dict(zip(names, page.rows[0], strict=True))
    assert row["_id"] == str(OID)
    assert row["n"] == 1 and row["big"] == 5 and row["f"] == 1.5 and row["s"] == "x"
    assert row["dec"] == "1.50"
    assert row["d"] == "2024-01-02T00:00:00+00:00"
    assert row["obj"] == f'{{"k": [1, {{"z": "{OID}"}}]}}'
    assert row["arr"] == "[1, 2]"
    assert row["nul"] is None
    assert row["bin"] == "0x01ff"
    assert dict(zip(names, page.rows[1], strict=True))["n"] is None
    types = {c.name: c.type_name for c in page.columns}
    assert types["_id"] == "objectId" and types["big"] == "long" and types["obj"] == "object"
    assert types["d"] == "date" and types["dec"] == "decimal" and types["nul"] == "null"


def _pages(cur):
    out = []
    while True:
        page = cur.fetch()
        out.append(page)
        if not page.has_more:
            return out


def test_claves_tardias_amplian_las_columnas_de_la_pagina():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": i, "a": i} for i in range(5)] + [{"_id": 5, "late": 1}]
    cur = drv.execute(Statement("db.u.find()"), fetch_size=3)
    assert [c.name for c in cur.columns] == ["_id", "a"]
    pages = _pages(cur)
    assert [c.name for c in pages[0].columns] == ["_id", "a"]
    last = pages[-1]
    assert [c.name for c in last.columns] == ["_id", "a", "late"]
    assert last.rows[-1] == (5, None, 1)
    for p in pages:
        assert all(len(r) == len(p.columns) for r in p.rows)
    assert sum(len(p.rows) for p in pages) == 6


def test_columnas_nuevas_van_al_final_y_las_paginas_solo_crecen():
    srv, drv = new()
    srv.docs[("app", "u")] = [
        {"_id": 0, "a": 1},
        {"_id": 1, "a": 2},
        {"_id": 2, "x": 1, "a": 3},
        {"_id": 3, "y": "t"},
        {"_id": 4, "a": 4},
    ]
    pages = _pages(drv.execute(Statement("db.u.find()"), fetch_size=2))
    widths = [len(p.columns) for p in pages]
    assert widths == sorted(widths)
    final = [c.name for c in pages[-1].columns]
    assert final[:2] == ["_id", "a"] and set(final) == {"_id", "a", "x", "y"}
    for p in pages:
        assert [c.name for c in p.columns] == final[: len(p.columns)]


def test_clave_de_la_fila_espiada_no_ensancha_la_pagina_anterior():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": 0}, {"_id": 1}, {"_id": 2, "z": 9}]
    cur = drv.execute(Statement("db.u.find()"), fetch_size=2)
    first = cur.fetch()
    assert [c.name for c in first.columns] == ["_id"] and first.has_more
    second = cur.fetch()
    assert [c.name for c in second.columns] == ["_id", "z"] and second.rows == ((2, 9),)


def test_paginacion_exacta_y_memoria_acotada():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": i} for i in range(25)]
    cur = drv.execute(Statement("db.u.find()"), fetch_size=10)
    sizes, pages = [], []
    while True:
        page = cur.fetch()
        sizes.append(len(page.rows))
        pages.append(page)
        assert srv.pulled - sum(sizes) <= 11
        if not page.has_more:
            break
    assert sizes == [10, 10, 5]
    assert [p.has_more for p in pages] == [True, True, False]
    assert pages[0].cursor and pages[-1].cursor is None
    assert cur.rowcount is None


@pytest.mark.parametrize("total", [0, 1, 10, 20])
def test_has_more_es_exacto_en_multiplos_de_la_pagina(total):
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": i} for i in range(total)]
    cur = drv.execute(Statement("db.u.find()"), fetch_size=10)
    got = 0
    while True:
        page = cur.fetch()
        got += len(page.rows)
        if not page.has_more:
            break
        assert page.rows
    assert got == total


def test_resultado_vacio_trae_columna_id_y_cierra_el_cursor():
    srv, drv = new()
    cur = drv.execute(Statement("db.u.find({a: 1})"))
    assert [c.name for c in cur.columns] == ["_id"]
    assert cur.has_more is False and cur.fetch().rows == ()
    assert srv.cursors[0].closed


def test_cerrar_a_medias_cierra_el_cursor_del_servidor():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": i} for i in range(50)]
    cur = drv.execute(Statement("db.u.find()"), fetch_size=5)
    cur.fetch()
    cur.close()
    assert srv.cursors[0].closed
    cur.close()


def test_un_cursor_activo_por_driver():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": i} for i in range(50)]
    first = drv.execute(Statement("db.u.find()"), fetch_size=5)
    drv.execute(Statement("db.u.find()"), fetch_size=5)
    assert first.closed and srv.cursors[0].closed


def test_aggregate_pasa_opciones_y_etiqueta():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": 1}]
    run(drv, "db.u.aggregate([{$match: {a: 1}}], {allowDiskUse: true, hint: {a: 1}})", 7)
    (_, _, _, args, kw) = srv.names("aggregate")[0]
    assert args == ([{"$match": {"a": 1}}],)
    assert kw["allowDiskUse"] is True and kw["hint"] == [("a", 1)] and kw["batchSize"] == 7
    assert kw["comment"].startswith("tdb-")


def test_count_distinct_y_estimated():
    srv, drv = new()
    srv.results["count_documents"] = 42
    srv.results["distinct"] = ["a", "b", {"k": 1}]
    srv.results["estimated_document_count"] = 9
    assert run(drv, "db.u.countDocuments({a: 1}, {limit: 5})").rows == ((42,),)
    assert srv.names("count_documents")[0][4]["limit"] == 5
    page = run(drv, "db.u.distinct('f', {a: 1})")
    assert [c.name for c in page.columns] == ["f"]
    assert page.rows == (("a",), ("b",), ('{"k": 1}',))
    assert run(drv, "db.u.estimatedDocumentCount()").rows == ((9,),)


def test_escrituras_devuelven_resumen_y_rowcount():
    srv, drv = new()
    srv.results["insert_one"] = result(inserted_id=OID)
    srv.results["insert_many"] = result(inserted_ids=[1, 2, 3])
    srv.results["update_many"] = result(matched_count=4, modified_count=3, upserted_id=None)
    srv.results["update_one"] = result(matched_count=0, modified_count=0, upserted_id=OID)
    srv.results["delete_many"] = result(deleted_count=6)
    cur = drv.execute(Statement("db.u.insertOne({a: 1})"))
    assert cur.rowcount == 1 and cur.fetch().rows == ((True, str(OID)),)
    cur = drv.execute(Statement("db.u.insertMany([{a: 1}, {a: 2}, {a: 3}])"))
    assert cur.rowcount == 3 and cur.fetch().rows == ((True, 3, "[1, 2, 3]"),)
    cur = drv.execute(Statement("db.u.updateMany({}, {$set: {a: 1}})"))
    assert cur.rowcount == 3
    assert cur.fetch().rows == ((True, 4, 3, None),)
    assert (
        drv.execute(Statement("db.u.updateOne({a: 9}, {$set: {a: 1}}, {upsert: true})")).rowcount
        == 1
    )
    cur = drv.execute(Statement("db.u.deleteMany({a: 1})"))
    assert cur.rowcount == 6 and cur.fetch().rows == ((True, 6),)
    ((_, _, _, args, kw),) = srv.names("update_one")
    assert args == ({"a": 9}, {"$set": {"a": 1}}) and kw["upsert"] is True


def test_find_one_and_update_devuelve_el_documento():
    srv, drv = new()
    srv.results["find_one_and_update"] = {"_id": 1, "a": 2}
    page = run(
        drv,
        "db.u.findOneAndUpdate({a: 1}, {$set: {a: 2}}, {returnNewDocument: true, sort: {a: 1}})",
    )
    assert page.rows == ((1, 2),)
    kw = srv.names("find_one_and_update")[0][4]
    assert kw["sort"] == [("a", 1)] and kw["return_document"] is ReturnDocument.AFTER
    assert "returnNewDocument" not in kw


def test_indices_y_administracion():
    srv, drv = new()
    srv.results["create_index"] = "a_1"
    srv.results["list_indexes"] = [{"v": 2, "key": {"_id": 1}, "name": "_id_"}]
    assert run(drv, "db.u.createIndex({a: 1}, {unique: true})").rows == (("a_1",),)
    kw = srv.names("create_index")[0]
    assert kw[3] == ([("a", 1)],) and kw[4]["unique"] is True
    assert run(drv, "db.u.getIndexes()").rows == ((2, '{"_id": 1}', "_id_"),)
    assert run(drv, "db.u.drop()").rows == ((True,),)
    run(drv, "db.u.dropIndex({a: 1})")
    assert srv.names("drop_index")[0][3] == ([("a", 1)],)
    run(drv, "db.dropDatabase()")
    assert srv.names("drop_database")[0][1] == "app"


def test_run_command_y_explain_como_lectura():
    srv, drv = new()
    srv.commands["explain"] = {"queryPlanner": {"winningPlan": {"stage": "COLLSCAN"}}, "ok": 1.0}
    page = run(drv, "db.u.find({a: 1}).explain('executionStats')")
    assert [c.name for c in page.columns] == ["queryPlanner", "ok"]
    assert "COLLSCAN" in page.rows[0][0]
    cmd = srv.names("command")[-1][3][0]
    assert (
        cmd["explain"] == {"find": "u", "filter": {"a": 1}} and cmd["verbosity"] == "executionStats"
    )
    assert srv.names("command")[-1][4]["codec_options"].tz_aware


def test_show_y_use():
    srv, drv = new()
    srv.collections["app"] = [
        {"name": "b", "type": "collection"}, {"name": "a", "type": "view"},
        {"name": "system.views", "type": "collection"},
    ]  # fmt: skip
    page = run(drv, "show dbs")
    assert [r[0] for r in page.rows] == ["admin", "app"]
    assert run(drv, "show collections").rows == (("a", "view"), ("b", "collection"))
    cur = drv.execute(Statement("use otra"))
    assert cur.columns == () and not cur.has_more
    run(drv, "db.u.find()")
    assert srv.names("find")[-1][1] == "otra"


def test_base_por_defecto_es_test_y_getsiblingdb_gana():
    srv, drv = new(database=None)
    run(drv, "db.u.find()")
    run(drv, "db.getSiblingDB('x').u.find()")
    assert [c[1] for c in srv.names("find")] == ["test", "x"]


def test_texto_rechazado_no_toca_el_servidor():
    srv, drv = new()
    before = len(srv.calls)
    for text in ("db.u.find({$where: 'x'})", "db.a.find(); db.b.drop()", "eval('1')", "db.u.foo()"):
        with pytest.raises(StatementRejected):
            drv.execute(Statement(text))
    assert len(srv.calls) == before
    assert drv.execute(Statement("db.u.find()")) is not None


def test_params_no_se_admiten():
    _, drv = new()
    with pytest.raises(DriverError, match="parámetros"):
        drv.execute(Statement("db.u.find()"), params=[1])


WRITES = [
    "db.u.insertOne({a: 1})", "db.u.insertMany([{a: 1}])", "db.u.updateOne({}, {$set: {a: 1}})",
    "db.u.updateMany({}, {$set: {a: 1}})", "db.u.replaceOne({}, {a: 1})", "db.u.deleteOne({})",
    "db.u.deleteMany({})", "db.u.findOneAndUpdate({}, {$set: {a: 1}})",
    "db.u.findOneAndReplace({}, {a: 1})", "db.u.findOneAndDelete({})", "db.u.drop()",
    "db.u.createIndex({a: 1})", "db.u.createIndexes([{a: 1}])", "db.u.dropIndex('a_1')",
    "db.u.dropIndexes()", "db.u.renameCollection('v')", "db.dropDatabase()",
    "db.createCollection('c')", "db.u.aggregate([{$out: 'x'}])",
    "db.u.aggregate([{$merge: {into: 'x'}}])", "db.runCommand({insert: 'u', documents: []})",
    "db.runCommand({drop: 'u'})", "db.runCommand({aggregate: 'u', pipeline: [{$out: 'x'}]})",
    "db.adminCommand({dropDatabase: 1})", "db.runCommand({delete: 'u', deletes: []})",
]  # fmt: skip


@pytest.mark.parametrize("text", WRITES)
def test_read_only_rechaza_toda_escritura_sin_tocar_el_servidor(text):
    srv, drv = new(read_only=True)
    before = len(srv.calls)
    with pytest.raises(StatementRejected, match="solo lectura"):
        drv.execute(Statement(text))
    assert len(srv.calls) == before
    assert drv.read_only is True


@pytest.mark.parametrize("text", WRITES)
def test_sin_read_only_las_escrituras_llegan_al_servidor(text):
    srv, drv = new()
    srv.results.update(
        insert_one=result(inserted_id=1), insert_many=result(inserted_ids=[1]),
        update_one=result(matched_count=0, modified_count=0, upserted_id=None),
        update_many=result(matched_count=0, modified_count=0, upserted_id=None),
        replace_one=result(matched_count=0, modified_count=0, upserted_id=None),
        delete_one=result(deleted_count=0), delete_many=result(deleted_count=0),
    )  # fmt: skip
    srv.results["create_indexes"] = ["a_1"]
    drv.execute(Statement(text)).close()
    assert srv.writes() or srv.names("aggregate")


@pytest.mark.parametrize(
    "text",
    [
        "db.u.find({a: 1})", "db.u.findOne()", "db.u.aggregate([{$match: {}}])",
        "db.u.countDocuments()", "db.u.distinct('a')", "db.u.getIndexes()", "show dbs",
        "show collections", "db.u.find().explain()", "db.runCommand({ping: 1})",
        "db.u.stats()", "db.getCollectionNames()", "use otra",
    ],
)  # fmt: skip
def test_read_only_permite_lecturas(text):
    srv, drv = new(read_only=True)
    srv.results.update(count_documents=1, distinct=[1], list_indexes=[])
    drv.execute(Statement(text)).close()


def test_read_only_no_se_confia_del_kind_del_statement():
    from tdb_contracts import StatementKind

    srv, drv = new(read_only=True)
    with pytest.raises(StatementRejected):
        drv.execute(Statement("db.u.drop()", StatementKind.SELECT))


def test_transacciones_no_soportadas_y_nunca_fingen_rollback():
    _, drv = new()
    for fn in (drv.begin, drv.commit, drv.rollback):
        with pytest.raises(DriverError, match="transacciones"):
            fn()
    assert drv.in_transaction is False


def test_metadatos_listados():
    srv, drv = new()
    srv.collections["app"] = [
        {"name": "z", "type": "collection"}, {"name": "a", "type": "collection"},
        {"name": "v", "type": "view"}, {"name": "system.profile", "type": "collection"},
    ]  # fmt: skip
    assert drv.list_databases() == ["admin", "app"]
    assert drv.list_tables() == ["a", "z"]
    assert drv.list_tables("otra") == []
    assert srv.names("list_collections")[-1][1] == "otra"


def test_describe_infiere_por_muestra_ordenada_y_acotada():
    srv, drv = new()
    srv.collections["app"] = [{"name": "u", "type": "collection"}]
    srv.docs[("app", "u")] = [{"_id": 1, "a": 1, "b": "x"}, {"_id": 2, "a": "y"}]
    cols = drv.describe("u")
    assert [(c.name, c.type_name) for c in cols] == [
        ("_id", "int"),
        ("a", "int|string"),
        ("b", "string"),
    ]
    kw = srv.names("find")[0][4]
    assert kw["sort"] == [("_id", 1)] and kw["limit"] == 100 and kw["max_time_ms"] > 0
    with pytest.raises(QueryError, match="no existe"):
        drv.describe("fantasma")
    srv.docs[("app", "u")] = []
    assert [c.name for c in drv.describe("u")] == ["_id"]


def test_schema_snapshot_con_indices_y_campos_inferidos():
    srv, drv = new()
    srv.collections["app"] = [
        {"name": "u", "type": "collection"}, {"name": "v", "type": "view"},
    ]  # fmt: skip
    srv.docs[("app", "u")] = [{"_id": 1, "z": 1, "a": "x"}, {"_id": 2, "z": 2}]
    srv.indexes[("app", "u")] = {
        "_id_": {"key": [("_id", 1)]},
        "z_1_a_-1": {"key": [("z", 1), ("a", -1)], "unique": True},
        "t_text": {"key": [("t", "text")]},
    }
    snap = drv.schema_snapshot()
    assert (snap.engine, snap.database) == (Engine.MONGODB, "app")
    (t,) = snap.tables
    assert t.name == "u" and t.primary_key == ("_id",) and t.foreign_keys == ()
    assert [c.name for c in t.columns] == ["_id", "a", "z"]
    assert {c.name: c.nullable for c in t.columns} == {"_id": False, "a": True, "z": False}
    assert [(i.name, i.columns, i.unique) for i in t.indexes] == [
        ("t_text", ("t",), False), ("z_1_a_-1", ("z", "a"), True),
    ]  # fmt: skip
    assert type(snap).from_dict(snap.to_dict()) == snap


def test_schema_snapshot_de_base_inexistente_falla():
    _, drv = new()
    with pytest.raises(QueryError, match="no existe"):
        drv.schema_snapshot("fantasma")


def test_use_database_valida_el_nombre():
    srv, drv = new()
    drv.use_database("otra")
    run(drv, "db.u.find()")
    assert srv.names("find")[-1][1] == "otra"
    with pytest.raises(ValueError, match="base inválido"):
        drv.use_database("a.b")
    assert drv.current_database() == "otra"


def test_ping_y_close_idempotente():
    srv, drv = new()
    assert drv.ping() is True
    drv.close()
    drv.close()
    assert srv.clients[0].closed and drv.ping() is False
    with pytest.raises(DriverClosed):
        drv.execute(Statement("db.u.find()"))


# ---- errores ---------------------------------------------------------------------------------


def test_auth_fallida_al_conectar_se_reconoce_sin_filtrar_la_clave():
    srv = FakeMongoServer()
    srv.connect_error = mongo_errors.OperationFailure(f"Authentication failed {PASSWORD}", 18)
    with pytest.raises(ConnectError) as ei:
        open_driver(conn(), PASSWORD, connect_factory=srv.connect)
    assert (ei.value.code, ei.value.sqlstate) == (18, "28000")
    assert PASSWORD not in str(ei.value)


def test_conexion_rechazada_es_connect_error_sin_clave():
    srv = FakeMongoServer()
    srv.connect_error = mongo_errors.ServerSelectionTimeoutError(f"timeout {PASSWORD}")
    with pytest.raises(ConnectError) as ei:
        open_driver(conn(), PASSWORD, ("127.0.0.1", 9), connect_factory=srv.connect)
    assert "127.0.0.1:9" in str(ei.value) and PASSWORD not in str(ei.value)
    srv.connect_error = ConnectionRefusedError("no")
    with pytest.raises(ConnectError):
        open_driver(conn(), PASSWORD, connect_factory=srv.connect)


def test_error_del_servidor_es_query_error_con_codigo_y_sin_clave():
    srv, drv = new()
    srv.errors["find"] = mongo_errors.OperationFailure(
        f"boom {PASSWORD}", 2, {"errmsg": f"bad {PASSWORD} filter"}
    )
    with pytest.raises(QueryError) as ei:
        drv.execute(Statement("db.u.find()"))
    assert ei.value.code == 2 and PASSWORD not in str(ei.value) and "***" in str(ei.value)
    assert drv.ping() is True


def test_clave_duplicada_muestra_el_mensaje_del_servidor():
    srv, drv = new()
    srv.errors["insert_one"] = mongo_errors.BulkWriteError(
        {"writeErrors": [{"code": 11000, "errmsg": "E11000 duplicate key"}]}
    )
    with pytest.raises(QueryError, match="E11000"):
        drv.execute(Statement("db.u.insertOne({_id: 1})"))


@pytest.mark.parametrize(
    "exc",
    [
        mongo_errors.AutoReconnect("down"),
        mongo_errors.NetworkTimeout("t"),
        mongo_errors.ServerSelectionTimeoutError("s"),
        mongo_errors.NotPrimaryError("n"),
        ConnectionResetError("reset"),
        mongo_errors.OperationFailure("shutdown", 91),
    ],
)
def test_caida_a_mitad_de_operacion_deja_el_driver_perdido(exc):
    srv, drv = new()
    srv.errors["find"] = exc
    with pytest.raises(ConnectionLost):
        drv.execute(Statement("db.u.find()"))
    with pytest.raises(ConnectionLost):
        drv.execute(Statement("db.u.find()"))
    assert drv.ping() is False
    assert srv.clients[0].closed
    drv.close()


def test_caida_durante_la_paginacion():
    srv, drv = new()
    srv.docs[("app", "u")] = [{"_id": i} for i in range(30)]
    cur = drv.execute(Statement("db.u.find()"), fetch_size=10)
    cur.fetch()
    srv.fail_next = mongo_errors.AutoReconnect("cortado")
    with pytest.raises(ConnectionLost):
        cur.fetch()
    assert cur.closed


def test_timeout_de_ejecucion_es_query_error():
    srv, drv = new()
    srv.errors["find"] = mongo_errors.ExecutionTimeout("agotado", 50, {"errmsg": "max time"})
    with pytest.raises(QueryError, match="max time") as ei:
        drv.execute(Statement("db.u.find()"))
    assert ei.value.code == 50


def test_documento_no_codificable_es_query_error():
    from bson.errors import InvalidDocument

    srv, drv = new()
    srv.errors["insert_one"] = InvalidDocument("no")
    with pytest.raises(QueryError, match="no codificable"):
        drv.execute(Statement("db.u.insertOne({a: 1})"))


def test_bugs_no_se_traducen():
    srv, drv = new()
    srv.errors["find"] = KeyError("bug")
    with pytest.raises(KeyError):
        drv.execute(Statement("db.u.find()"))


# ---- cancelación -----------------------------------------------------------------------------


def test_cancel_manda_kill_op_al_operation_correcto_y_la_conexion_se_reutiliza():
    srv, drv = new()
    srv.block = True
    out = {}

    def worker():
        try:
            drv.execute(Statement("db.u.aggregate([{$match: {}}])"))
        except Exception as exc:  # noqa: BLE001
            out["exc"] = exc

    th = threading.Thread(target=worker)
    th.start()
    assert srv.started.wait(2)
    drv.cancel()
    th.join(5)
    assert isinstance(out["exc"], QueryCancelled) and out["exc"].code == 11601
    kill = [c for c in srv.calls if c[0] == "command" and c[2] == "killOp"]
    assert len(kill) == 1 and kill[0][3][0] == {"killOp": 1, "op": 77}
    srv.block = False
    assert run(drv, "db.u.find()").rows == ()


def test_cancel_sin_operacion_no_hace_nada():
    srv, drv = new()
    drv.cancel()
    assert not [c for c in srv.calls if c[2] == "killOp"]


def test_cancel_sobre_driver_cerrado_o_perdido():
    srv, drv = new()
    srv.errors["find"] = mongo_errors.AutoReconnect("x")
    with pytest.raises(ConnectionLost):
        drv.execute(Statement("db.u.find()"))
    with pytest.raises(ConnectionLost):
        drv.cancel()
    drv.close()
    with pytest.raises(DriverClosed):
        drv.cancel()


def test_cancel_sin_permiso_es_cancel_failed():
    from tdb_driver import CancelFailed

    srv, drv = new()
    srv.block = True
    srv.errors["command:killOp"] = mongo_errors.OperationFailure("not authorized", 13)
    th = threading.Thread(target=lambda: _quiet(drv))
    th.start()
    assert srv.started.wait(2)
    try:
        with pytest.raises(CancelFailed):
            drv.cancel()
    finally:
        srv.released.set()
        th.join(5)


def _quiet(drv):
    try:
        drv.execute(Statement("db.u.aggregate([{$match: {}}])"))
    except Exception:  # noqa: BLE001, S110
        pass


def test_etiquetas_de_cancelacion_son_unicas_por_operacion():
    srv, drv = new()
    run(drv, "db.u.find()")
    run(drv, "db.u.find()")
    tokens = [c[4]["comment"] for c in srv.names("find")]
    assert len(set(tokens)) == 2
