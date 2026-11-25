# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de mongoparse: kind, riesgos y colecciones por operación.
import pytest
from mongoparse_helpers import label, risks
from tdb_mongoparse import parse_script

BS = chr(92)

CASES = [
    ("db.u.find()", "select: select_without_where_or_limit | u"),
    ("db.u.find({})", "select: select_without_where_or_limit | u"),
    ("db.u.find({}).limit(5)", "select: | u"),
    ("db.u.find({}).limit(0)", "select: select_without_where_or_limit | u"),
    ("db.u.find({a: 1})", "select: | u"),
    ("db.u.find({a: 1}).sort({a: 1}).skip(2).limit(3).toArray()", "select: | u"),
    ("db.u.findOne()", "select: | u"),
    ("db.u.countDocuments({})", "select: | u"),
    ("db.u.distinct('a')", "select: | u"),
    ("db.u.aggregate([{$match: {a: 1}}])", "select: | u"),
    ("db.u.getIndexes()", "select: | u"),
    ("db.u.explain().find({a: 1})", "select: | u"),
    ("show dbs", "select:"),
    ("show collections", "select:"),
    ("db.u.insertOne({a: 1})", "insert: write | u"),
    ("db.u.insertMany([{a: 1}])", "insert: write | u"),
    ("db.u.updateOne({_id: 1}, {$set: {a: 1}})", "update: write | u"),
    ("db.u.updateOne({}, {$set: {a: 1}})", "update: update_without_where write | u"),
    ("db.u.updateMany({}, {$set: {a: 1}})", "update: update_without_where write | u"),
    ("db.u.updateMany({$expr: true}, {$set: {a: 1}})", "update: update_without_where write | u"),
    ("db.u.updateMany({$or: [{}]}, {$set: {a: 1}})", "update: update_without_where write | u"),
    ("db.u.replaceOne({}, {a: 1})", "update: update_without_where write | u"),
    ("db.u.findOneAndUpdate({_id: 1}, {$inc: {n: 1}})", "update: write | u"),
    ("db.u.bulkWrite([{insertOne: {document: {a: 1}}}])", "update: write | u"),
    ("db.u.bulkWrite([{deleteMany: {filter: {}}}])", "update: delete_without_where write | u"),
    ("db.u.deleteMany({})", "delete: delete_without_where write | u"),
    ("db.u.deleteMany({ })", "delete: delete_without_where write | u"),
    ("db.u.deleteMany({$expr: true})", "delete: delete_without_where write | u"),
    ("db.u.deleteMany({$or: [{}]})", "delete: delete_without_where write | u"),
    ("db.u.deleteMany({a: 1})", "delete: write | u"),
    ("db.u.deleteOne({_id: 1})", "delete: write | u"),
    ("db.u.findOneAndDelete({})", "delete: delete_without_where write | u"),
    ("db.u.remove({})", "delete: delete_without_where write | u"),
    ("db.u.remove({a: 1})", "delete: write | u"),
    ("db.u.drop()", "ddl: drop ddl write | u"),
    ("db.dropDatabase()", "ddl: drop ddl write"),
    ("db.u.dropIndex('a_1')", "ddl: drop ddl write | u"),
    ("db.u.dropIndexes()", "ddl: drop ddl write | u"),
    ("db.u.createIndex({a: 1})", "ddl: ddl write | u"),
    ("db.u.renameCollection('v')", "ddl: ddl write | u v"),
    ("db.u.renameCollection('v', true)", "ddl: drop ddl write | u v"),
    ("db.u.collMod({})", "ddl: ddl write | u"),
    ("db.u.convertToCapped(100)", "ddl: ddl write | u"),
    ("db.createCollection('n')", "ddl: ddl write | n"),
    ("db.u.aggregate([{$out: 'x'}])", "other: ddl write | u x"),
    ("db.u.aggregate([{$merge: {into: 'x'}}])", "other: ddl write | u x"),
    ("db.runCommand({ping: 1})", "select:"),
    ("db.adminCommand({listDatabases: 1})", "select:"),
    ("db.runCommand({find: 'u'})", "select: select_without_where_or_limit | u"),
    ("db.runCommand({drop: 'u'})", "other: drop ddl write unclassified"),
    ("db.runCommand({serverStatus: 1})", "other: unclassified"),
    ("db.getSiblingDB('o').u.drop()", "ddl: drop ddl write | o.u"),
    ("db.getSiblingDB('o').dropDatabase()", "ddl: drop ddl write"),
]


@pytest.mark.parametrize(("script", "want"), CASES)
def test_clasificacion(script, want):
    (stmt,) = parse_script(script)
    assert label(stmt) == want


@pytest.mark.parametrize(
    "script",
    [
        "db.u.find().forEach(function(d) { db.v.insertOne(d) })",
        "db.u.find().forEach(d => db.v.deleteOne({_id: d._id}))",
        "db.u.find({$where: 'this.a == 1'})",
        "db.u.find({$where: function() { return true }})",
        "db.u.aggregate([{$addFields: {v: {$function: {body: 'x', args: [], lang: 'js'}}}}])",
        "db.u.aggregate([{$group: {_id: 1, v: {$accumulator: {init: 'x'}}}}])",
        "db.u.mapReduce(function() {}, function() {}, {out: 'x'})",
        "var x = db.u.find()",
        "let x = 1",
        "const x = 1",
        "for (var i = 0; i < 3; i++) { db.x.drop() }",
        "while (true) {}",
        "(() => db.u.drop())()",
        "function f() { db.u.drop() }",
        "eval('db.u.drop()')",
        "db.eval('db.u.drop()')",
        "sleep(1000)",
        "load('x.js')",
        "require('fs')",
        "use otra",
        "show users",
        "db.getMongo().getDB('x').dropDatabase()",
        "db.u.find().toArray().forEach(printjson)",
        "db.u.find({a: 1}).foo()",
        "db.u.save({a: 1})",
        "db.u.update({}, {$set: {a: 1}}, {multi: true})",
        "db.u.insert({a: 1})",
        "db.u.findAndModify({query: {}, remove: true})",
        "db.u.getCollection",
        "db",
        "x",
    ],
)
def test_javascript_y_operaciones_fuera_de_lista_son_unclassified(script):
    (stmt,) = parse_script(script)
    assert "unclassified" in risks(stmt)
    assert stmt.kind.value != "select"


def test_unclassified_se_suma_a_los_riesgos_conocidos():
    (s,) = parse_script("db.u.deleteMany({$and: []})")
    assert {"delete_without_where", "write", "unclassified"} <= risks(s)
    (s,) = parse_script("db.u.deleteMany({}).foo()")
    assert {"delete_without_where", "write", "unclassified"} <= risks(s)
    (s,) = parse_script("db.u.drop().foo()")
    assert {"drop", "ddl", "write", "unclassified"} <= risks(s)


def test_and_vacio_es_error_y_unclassified():
    for f in ("{$and: []}", "{$or: []}", "{$nor: []}"):
        (s,) = parse_script(f"db.u.find({f})")
        assert "unclassified" in risks(s)


def test_filtros_no_vacios_no_marcan():
    for f in (
        "{_id: {$exists: false}}",
        "{$expr: false}",
        "{$expr: {$gt: ['$a', 1]}}",
        "{$and: [{a: 1}, {}]}",
        "{a: 1, $expr: true}",
    ):
        (s,) = parse_script(f"db.u.deleteMany({f})")
        assert "delete_without_where" not in risks(s), f


def test_filtros_siempre_verdaderos_marcan():
    for f in (
        "{}",
        "null",
        "undefined",
        "{$expr: true}",
        "{$expr: 1}",
        "{$expr: 'x'}",
        "{$expr: NaN}",
        "{$expr: {$literal: true}}",
        "{$or: [{}]}",
        "{$or: [{a: 1}, {$expr: true}]}",
        "{$and: [{}, {$expr: true}]}",
        "{$comment: 'x'}",
    ):
        (s,) = parse_script(f"db.u.deleteMany({f})")
        assert "delete_without_where" in risks(s), f


def test_proto_se_trata_como_codigo():
    (s,) = parse_script("db.u.deleteMany({__proto__: {a: 1}})")
    assert {"delete_without_where", "unclassified"} <= risks(s)


def test_limit_no_numerico_o_no_finito_no_acota():
    for lim in ("'a'", "NaN", "Infinity", "0.5", "0", "undefined"):
        (s,) = parse_script(f"db.u.find().limit({lim})")
        assert "select_without_where_or_limit" in risks(s), lim
    for lim in ("1", "-1", "10", "1e3", "NumberLong(5)"):
        (s,) = parse_script(f"db.u.find().limit({lim})")
        assert "select_without_where_or_limit" not in risks(s), lim


def test_aggregate_con_out_anidado_en_facet_o_union():
    for p in (
        "[{$facet: {a: [{$out: 'x'}]}}]",
        "[{$unionWith: {coll: 'o', pipeline: [{$merge: {into: 'z'}}]}}]",
    ):
        (s,) = parse_script(f"db.u.aggregate({p})")
        assert {"ddl", "write"} <= risks(s)
        assert s.kind.value == "other"


def test_tipos_de_valores_soportados():
    script = (
        "db.u.find({a: ObjectId('507f1f77bcf86cd799439011'), b: ISODate('2024-01-01'), "
        "c: NumberLong(5), d: new Date('2024-01-01'), e: /^a/i, f: 'it" + BS + "'s', "
        'g: "d' + BS + '"q", h: [1, 2.5, -3, 0x1F, 1e3,], i: null, j: undefined, k: true, '
        "'l': {m: {}}, 5: 1, // c\n n: 1 /* c */, })"
    )
    (s,) = parse_script(script)
    assert label(s) == "select: | u"


@pytest.mark.parametrize(
    "script",
    [
        "db.u.find({a: x})",
        "db.u.find({a: Date.now()})",
        "db.u.find({a: `x`})",
        "db.u.find({a})",
        "db.u.find({...x})",
        "db.u.find({[x]: 1})",
        "db.u.find({a: 1,, b: 2})",
        "db.u.find([1,,2])",
        "db.u.find({a: 10n})",
        "db.u.find({a: '\\01'})",
        "db.u.find({a: 'x\\u{110000}'})",
        "db.u.find({a: 1",
        "db.u.find({a: 'x})",
        "db.u.find({a: 1}))",
        "db.u.find({a: Object('x')})",
        "db.u.find({a: ObjectId(x)})",
        "db?.u.find()",
        "db.u?.find()",
        "db.u[0].find()",
        "db[x].find()",
        "db['a' + 'b'].find()",
    ],
)
def test_sintaxis_fuera_del_subconjunto_es_unclassified(script):
    (s,) = parse_script(script)
    assert "unclassified" in risks(s)


@pytest.mark.parametrize(
    "f",
    [
        "{$alwaysTrue: 1}",
        "{$jsonSchema: {}}",
        "{$sampleRate: 1}",
        "{a: 1, $foo: 1}",
        "{$and: [{$foo: 1}]}",
    ],
)
def test_operador_de_filtro_desconocido_falla_cerrado(f):
    (s,) = parse_script(f"db.u.deleteMany({f})")
    assert {"delete_without_where", "write", "unclassified"} <= risks(s)
    (s,) = parse_script(f"db.u.updateMany({f}, {{$set: {{a: 1}}}})")
    assert {"update_without_where", "write", "unclassified"} <= risks(s)
    (s,) = parse_script(f"db.u.find({f})")
    assert s.kind.value == "other"
    assert "unclassified" in risks(s)


def test_operadores_dentro_de_un_campo_y_text_no_fallan():
    for f in ("{a: {$foo: 1}}", "{$text: {$search: 'x'}}", "{a: {$gt: 1}}"):
        (s,) = parse_script(f"db.u.deleteMany({f})")
        assert "unclassified" not in risks(s), f


def test_variables_del_sistema_en_expr_son_verdaderas():
    for v in ("'$$ROOT'", "'$$CURRENT'", "'$$NOW'"):
        (s,) = parse_script(f"db.u.deleteMany({{$expr: {v}}})")
        assert "delete_without_where" in risks(s), v
    for v in ("'$a'", "'$$REMOVE'"):
        (s,) = parse_script(f"db.u.deleteMany({{$expr: {v}}})")
        assert "delete_without_where" not in risks(s), v
