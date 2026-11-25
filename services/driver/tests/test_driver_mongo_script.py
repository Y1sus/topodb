# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del intérprete mongosh: sentencias aceptadas, rechazos (JS, multi-sentencia) y valores.
import datetime as dt
import uuid

import pytest
from bson import Decimal128, Int64, ObjectId, Timestamp
from bson.regex import Regex
from tdb_driver import StatementRejected
from tdb_driver.mongo_script import check_db_name, command_is_write, parse_script

OID = "507f1f77bcf86cd799439011"


def ok(text):
    return parse_script(text)


@pytest.mark.parametrize(
    ("text", "op", "write"),
    [
        ("db.u.find()", "find", False),
        ("db.u.find({a: 1})", "find", False),
        ("db.u.findOne({a: 1})", "find", False),
        ("db.u.aggregate([{$match: {a: 1}}])", "aggregate", False),
        ("db.u.aggregate([{$match: {a: 1}}, {$out: 'x'}])", "aggregate", True),
        ("db.u.aggregate([{$merge: {into: 'x'}}])", "aggregate", True),
        ("db.u.count({a: 1})", "count_documents", False),
        ("db.u.countDocuments()", "count_documents", False),
        ("db.u.estimatedDocumentCount()", "estimated_count", False),
        ("db.u.distinct('a')", "distinct", False),
        ("db.u.insertOne({a: 1})", "insert_one", True),
        ("db.u.insertMany([{a: 1}, {a: 2}])", "insert_many", True),
        ("db.u.updateOne({a: 1}, {$set: {b: 2}})", "update_one", True),
        ("db.u.updateMany({}, {$inc: {b: 1}}, {upsert: true})", "update_many", True),
        ("db.u.updateOne({a: 1}, [{$set: {b: 2}}])", "update_one", True),
        ("db.u.replaceOne({a: 1}, {a: 2})", "replace_one", True),
        ("db.u.deleteOne({a: 1})", "delete_one", True),
        ("db.u.deleteMany({a: 1})", "delete_many", True),
        (
            "db.u.findOneAndUpdate({a: 1}, {$set: {b: 1}}, {returnNewDocument: true})",
            "find_one_and_update",
            True,
        ),
        ("db.u.findOneAndReplace({a: 1}, {a: 2})", "find_one_and_replace", True),
        ("db.u.findOneAndDelete({a: 1})", "find_one_and_delete", True),
        ("db.u.drop()", "drop", True),
        ("db.u.createIndex({a: 1}, {unique: true})", "create_index", True),
        ("db.u.createIndexes([{a: 1}, {b: -1}])", "create_indexes", True),
        ("db.u.dropIndex('a_1')", "drop_index", True),
        ("db.u.dropIndex({a: 1})", "drop_index", True),
        ("db.u.dropIndexes()", "drop_indexes", True),
        ("db.u.getIndexes()", "list_indexes", False),
        ("db.u.renameCollection('v')", "rename", True),
        ("db.u.stats()", "command", False),
        ("db.stats()", "command", False),
        ("db.version()", "command", False),
        ("db.getCollectionNames()", "list_collection_names", False),
        ("db.getCollectionInfos()", "list_collection_infos", False),
        ("db.getName()", "db_name", False),
        ("db.dropDatabase()", "drop_database", True),
        ("db.createCollection('c', {capped: true, size: 100})", "create_collection", True),
        ("db.aggregate([{$documents: [{a: 1}]}])", "aggregate", False),
        ("db.runCommand({ping: 1})", "command", False),
        ("db.runCommand('ping')", "command", False),
        ("db.adminCommand({listDatabases: 1})", "command", False),
        ("db.runCommand({insert: 'c', documents: [{a: 1}]})", "command", True),
        ("db.runCommand({aggregate: 'c', pipeline: [{$out: 'x'}], cursor: {}})", "command", True),
        ("db.runCommand({find: 'c'})", "command", False),
        ("db.runCommand({explain: {find: 'c'}, verbosity: 'queryPlanner'})", "command", False),
        ("db.runCommand({explain: {delete: 'c', deletes: []}})", "command", True),
        ("show dbs", "show_dbs", False),
        ("show databases", "show_dbs", False),
        ("show collections", "show_collections", False),
        ("show tables", "show_collections", False),
        ("use app", "use", False),
    ],
)
def test_sentencias_aceptadas(text, op, write):
    plan = ok(text)
    assert (plan.op, plan.write) == (op, write)


def test_find_encadenado_arma_el_plan():
    plan = ok(
        "db.u.find({a: 1}, {n: 1}).sort({a: -1}).skip(2).limit(5).hint({a: 1}).maxTimeMS(100)"
    )
    assert plan.collection == "u"
    assert plan.args == {
        "filter": {"a": 1},
        "projection": {"n": 1},
        "sort": {"a": -1},
        "skip": 2,
        "limit": 5,
        "hint": {"a": 1},
        "maxTimeMS": 100,
    }


def test_find_acepta_opciones_como_tercer_argumento_y_noops():
    plan = ok("db.u.find({}, {}, {sort: {a: 1}, limit: 3}).toArray()")
    assert plan.args["sort"] == {"a": 1}
    assert plan.args["limit"] == 3
    assert ok("db.u.find().pretty().batchSize(10)").op == "find"


def test_find_one_fuerza_limite_uno_y_no_encadena():
    assert ok("db.u.findOne({a: 1})").args["limit"] == 1
    with pytest.raises(StatementRejected):
        ok("db.u.findOne({a: 1}).sort({a: 1})")


def test_count_y_size_de_cursor():
    plan = ok("db.u.find({a: 1}).limit(5).count()")
    assert plan.op == "count_documents"
    assert "limit" not in plan.args["options"]
    plan = ok("db.u.find({a: 1}).limit(5).size()")
    assert plan.args["options"]["limit"] == 5


@pytest.mark.parametrize(
    "text",
    [
        'db.u.find({a: 1}).explain("executionStats")',
        "db.u.find().explain()",
        "db.u.explain().find({a: 1})",
        "db.u.explain('allPlansExecution').aggregate([{$match: {}}])",
        "db.u.aggregate([{$match: {}}]).explain('executionStats')",
        "db.u.explain().count({a: 1})",
        "db.u.explain().distinct('a')",
    ],
)
def test_explain_es_un_comando_de_lectura(text):
    plan = ok(text)
    assert plan.op == "command"
    assert not plan.write
    assert next(iter(plan.args["cmd"])) == "explain"
    assert plan.args["cmd"]["verbosity"] in {"queryPlanner", "executionStats", "allPlansExecution"}


def test_explain_de_find_lleva_sort_y_limit():
    cmd = ok("db.u.find({a: 1}).sort({a: 1}).limit(3).explain('executionStats')").args["cmd"]
    assert cmd == {
        "explain": {"find": "u", "filter": {"a": 1}, "sort": {"a": 1}, "limit": 3},
        "verbosity": "executionStats",
    }


def test_explain_de_aggregate_con_out_es_escritura():
    assert ok("db.u.explain().aggregate([{$out: 'x'}])").write is True


@pytest.mark.parametrize(
    ("text", "coll", "db"),
    [
        ('db.getCollection("a-b").find()', "a-b", None),
        ("db['x.y'].find()", "x.y", None),
        ("db.system.users.find()", "system.users", None),
        ('db.getSiblingDB("other").c.find()', "c", "other"),
        ('db.getCollection("a").b.find()', "a.b", None),
    ],
)
def test_nombres_de_coleccion_y_base(text, coll, db):
    plan = ok(text)
    assert (plan.collection, plan.database) == (coll, db)


def test_comentarios_espacios_y_punto_y_coma_final():
    text = """
    // consulta
    db.u
      .find({a: 1 /* inline */})   // cola
      .limit(2);
    """
    assert ok(text).args["limit"] == 2


def test_valores_js_se_convierten_a_bson():
    plan = ok(
        f"db.u.insertOne({{_id: ObjectId('{OID}'), d: ISODate('2024-01-02T03:04:05Z'), "
        "e: new Date(0), l: NumberLong('9007199254740993'), i: NumberInt(3), "
        "dec: NumberDecimal('1.50'), u: UUID('12345678-1234-5678-1234-567812345678'), "
        "t: Timestamp(1, 2), r: /a.b/i, n: null, x: undefined, f: 1.5, neg: -7, "
        "'quoted key': 'it\\'s', arr: [1, 'a', true,], inf: -Infinity})"
    )
    d = plan.args["doc"]
    assert d["_id"] == ObjectId(OID)
    assert d["d"] == dt.datetime(2024, 1, 2, 3, 4, 5, tzinfo=dt.UTC)
    assert d["e"] == dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
    assert d["l"] == Int64(9007199254740993) and isinstance(d["l"], Int64)
    assert d["i"] == 3
    assert d["dec"] == Decimal128("1.50")
    assert d["u"] == uuid.UUID("12345678-1234-5678-1234-567812345678")
    assert d["t"] == Timestamp(1, 2)
    assert d["r"] == Regex("a.b", "i")
    assert d["n"] is None and d["x"] is None
    assert d["f"] == 1.5 and d["neg"] == -7
    assert d["quoted key"] == "it's"
    assert d["arr"] == [1, "a", True]
    assert d["inf"] == float("-inf")


def test_cadenas_con_escapes_y_unicode():
    plan = ok(r"""db.u.insertOne({a: "l1\nl2\té😀\x41", b: 'comilla \" y \\'})""")
    assert plan.args["doc"]["a"] == "l1\nl2\té😀A"
    assert plan.args["doc"]["b"] == 'comilla " y \\'


def test_regex_con_corchetes_y_barras():
    plan = ok(r"db.u.find({a: /[/]x\/y/im})")
    assert plan.args["filter"]["a"] == Regex(r"[/]x\/y", "im")


def test_nuevo_objectid_y_fecha_actual_se_generan():
    d = ok("db.u.insertOne({_id: new ObjectId(), t: new Date(), s: ISODate()})").args["doc"]
    assert isinstance(d["_id"], ObjectId)
    assert isinstance(d["t"], dt.datetime) and isinstance(d["s"], dt.datetime)


@pytest.mark.parametrize(
    "text",
    [
        "db.u.find({$where: 'this.a == 1'})",
        "db.u.find({a: {$where: 'x'}})",
        "db.u.find({$or: [{$where: 'x'}]})",
        "db.u.aggregate([{$addFields: {x: {$function: {body: 'f', args: [], lang: 'js'}}}}])",
        "db.u.aggregate([{$group: {_id: 1, x: {$accumulator: {init: 'f'}}}}])",
        "db.u.updateOne({$where: 'x'}, {$set: {a: 1}})",
        "db.u.deleteMany({$where: 'x'})",
        "db.u.createIndex({a: 1}, {partialFilterExpression: {$where: 'x'}})",
        "db.runCommand({find: 'u', filter: {$where: 'x'}})",
        "db.runCommand({eval: 'x'})",
        "db.runCommand({mapReduce: 'u', map: 'f', reduce: 'f', out: 'x'})",
        "db.u.mapReduce(function(){}, function(){}, {out: 'x'})",
        "db.eval('1')",
        "db.u.find({a: function() { return 1 }})",
        "db.u.find({a: () => 1})",
        "db.u.find({a: `x`})",
        "db.u.find({a: x})",
        "db.u.find({a: 1 + 2})",
        "db.u.find({a: Math.random()})",
        "db.u.find({a: Date()})",
        "db.u.find({a: new Foo()})",
        "db.u.find({a: ObjectId('zzz')})",
        "db.u.find({a: ISODate('no es fecha')})",
        "db.u.find({a: /x/g})",
        "db.u.find({a: 0x10})",
        "db.u.find({[a]: 1})",
        "db.u.find({a})",
        "db.u.find({a: 1,, b: 2})",
        "db.u.find({a: [1,,2]})",
        "db.u.find({a: 1",
        "db.u.find({a: 'sin cerrar})",
        "db.u.find(",
        "db.u.find().sort({a: 1}).foo()",
        "db.u.find().tailable()",
        "db.u.find().forEach(function(d) {})",
        "db.u.find().map(function(d) { return d })",
        "db.u.find().toArray().length",
        "db.u.find().explain().sort({a: 1})",
        "db.u.find().count().x()",
        "db.u.bulkWrite([])",
        "db.u.watch()",
        "db.u.save({a: 1})",
        "db.u.remove({})",
        "db.u.update({}, {})",
        "db.u.deleteMany()",
        "db.u.updateOne({a: 1}, {a: 2})",
        "db.u.updateOne({a: 1}, {})",
        "db.u.replaceOne({a: 1}, {$set: {a: 2}})",
        "db.u.insertOne()",
        "db.u.insertOne([1])",
        "db.u.insertMany({a: 1})",
        "db.u.find({}, {}, {foo: 1})",
        "db.u.find().limit(-1)",
        "db.u.find().limit('5')",
        "db.u.find().limit(1.5)",
        "db.u.find().sort(1)",
        "db.u.aggregate({$match: {}})",
        "db.u.aggregate([{$match: {}, $limit: 1}])",
        "db.u.aggregate([1])",
        "db.u",
        "db.u.find",
        "db.u.find.limit",
        "db",
        "db.",
        "db.u.explain()",
        "db.u.explain().foo()",
        "db.getSiblingDB('a.b').c.find()",
        "db.getCollection('').find()",
        "db.getCollection('$x').find()",
        "db.runCommand({shutdown: 1})",
        "db.runCommand({dropAllUsersFromDatabase: 1})",
        "db.runCommand({createUser: 'x', pwd: 'y', roles: []})",
        "db.runCommand({})",
        "db.runCommand([])",
        "db.adminCommand({killOp: 1, op: 1})",
        "db.runCommand({explain: 1})",
        "db.runCommand({explain: {shutdown: 1}})",
        "db.u.renameCollection('$bad')",
        "db.createCollection('c', {foo: 1})",
        "db.u.createIndex({a: 1}, {foo: 1})",
        "db.u.find({a: 1}); db.u.find({b: 1})",
        "db.u.find({a: 1})\ndb.u.find({b: 1})",
        "db.u.find({a: 1});;",
        "db.u.find({a: 1}); drop",
        "db.u.insertOne({a: 1}); db.u.drop()",
        "show profile",
        "show users",
        "use",
        "use a.b",
        "use a; use b",
        "var x = db.u.find()",
        "x = 1",
        "print('hola')",
        "load('x.js')",
        "require('fs')",
        "process.exit()",
        "sleep(1000)",
        "quit()",
        "",
        "   ",
        "// solo comentario",
        "db.u.find() /* sin cerrar",
        "DB.u.find()",
        "Db.u.find()",
        "db.u.find()  garbage",
        "db.u.find() || db.u.drop()",
        "db.u.find()\n.limit(1)\ndb.u.drop()",
        "1;db.u.drop()",
    ],
)
def test_sentencias_rechazadas(text):
    with pytest.raises(StatementRejected):
        ok(text)


def test_bomba_de_anidamiento_se_rechaza_sin_recursion_infinita():
    with pytest.raises(StatementRejected, match="anidamiento"):
        ok("db.u.find(" + "[" * 5000 + "]" * 5000 + ")")
    with pytest.raises(StatementRejected, match="anidamiento"):
        ok("db.u.find(" + "{a:" * 300 + "1" + "}" * 300 + ")")


def test_texto_gigante_se_rechaza():
    with pytest.raises(StatementRejected):
        ok("db.u.find({a: '" + "x" * 8_100_000 + "'})")


def test_entradas_que_no_son_texto():
    with pytest.raises(StatementRejected):
        parse_script(None)  # type: ignore[arg-type]


def test_rechazo_incluye_posicion_y_es_query_error():
    from tdb_driver import QueryError

    with pytest.raises(StatementRejected, match="posición") as ei:
        ok("db.u.find({a: x})")
    assert isinstance(ei.value, QueryError)


def test_js_dentro_de_una_cadena_no_es_clave_y_no_se_rechaza():
    assert ok("db.u.find({a: '$where'})").op == "find"


@pytest.mark.parametrize(
    ("cmd", "write"),
    [
        ({"ping": 1}, False),
        ({"PING": 1}, False),
        ({"insert": "c"}, True),
        ({"findAndModify": "c"}, True),
        ({"dropDatabase": 1}, True),
        ({"aggregate": "c", "pipeline": [{"$match": {}}]}, False),
        ({"aggregate": "c", "pipeline": [{"$facet": {"a": [{"$out": "x"}]}}]}, True),
        ({"explain": {"update": "c"}}, True),
    ],
)
def test_command_is_write(cmd, write):
    assert command_is_write(cmd) is write


def test_command_is_write_falla_cerrado_con_comandos_desconocidos():
    for cmd in ({"foo": 1}, {"shutdown": 1}, {}):
        with pytest.raises(StatementRejected):
            command_is_write(cmd)


def test_nombres_de_base_validos_e_invalidos():
    assert check_db_name("app_1") == "app_1"
    for bad in ("", "a.b", "a b", 'a"b', "a/b", "a\0b", "x" * 64, "a$b"):
        with pytest.raises(ValueError, match="base inválido"):
            check_db_name(bad)
