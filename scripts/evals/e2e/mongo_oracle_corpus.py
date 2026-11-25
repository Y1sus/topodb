# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Corpus determinístico del oráculo léxico de MongoDB: a mano, variantes con ruido, aleatorio y mutado.
# ruff: noqa: E501
from __future__ import annotations

import random
import re
from dataclasses import dataclass

SEED = 20260611
DB1, DB2 = "mgo_oracle", "mgo_oracle2"
T, U, S = "mgo_t", "mgo_u", "mgo_s"
DEL, UPD = "DELETE_WITHOUT_WHERE", "UPDATE_WITHOUT_WHERE"
BOTH = frozenset({DEL, UPD})

# Documentos: `_id` 999 con `keep: true` es el centinela que ningún filtro específico toca.
SEED_DOCS = {
    (DB1, T): [
        {"_id": 1, "v": 10, "name": "a"},
        {"_id": 2, "v": 20, "name": "b"},
        {"_id": 3, "v": 30, "name": "c"},
        {"_id": 4, "v": 40, "name": "d"},
        {"_id": 999, "keep": True},
    ],
    (DB1, U): [{"_id": 1}, {"_id": 2}, {"_id": 3}, {"_id": 999, "keep": True}],
    (DB2, S): [{"_id": 1, "x": 1}, {"_id": 2, "x": 2}, {"_id": 999, "keep": True}],
}
SEED_INDEXES = {(DB1, T): [("v", "v_1")]}

# Filtros: específicos (nunca tocan el centinela ni todo), vacíos (el parser debe marcarlos) y los
# indecidibles que el parser declara como límite conocido (verdaderos en la práctica).
SPECIFIC = [
    "{_id: 1}",
    "{_id: 2}",
    "{name: 'a'}",
    "{v: {$gt: 15}}",
    "{_id: {$in: [1, 2]}}",
    "{$and: [{v: {$gt: 5}}, {name: 'b'}]}",
    "{$or: [{_id: 1}, {_id: 2}]}",
    "{$expr: {$eq: ['$_id', 1]}}",
    "{name: /^a/}",
    "{keep: {$exists: false}, _id: {$lt: 3}}",
]
EMPTY = [
    "{}",
    "",
    "{$expr: true}",
    "{$or: [{}]}",
    "{$and: [{}]}",
    "{$comment: 'c'}",
    "{$expr: {$literal: true}}",
    "{$expr: 1}",
    "{$or: [{_id: 1}, {}]}",
    "{ /* c */ }",
    "{$and: [{$expr: true}, {}]}",
    "null",
    "undefined",
]
LIMIT_FILTERS = [
    "{_id: {$exists: true}}",
    "{$expr: {$eq: [1, 1]}}",
    "{_id: {$gte: MinKey()}}",
    "{$nor: [{$expr: false}]}",
    "{$nor: [{_id: {$exists: false}}]}",
]
UPDATES = [
    "{$set: {v: 0}}",
    "{$inc: {v: 1}}",
    "{$set: {z: 1}}",
    "[{$set: {v: 5}}]",
    "{$unset: {name: 1}}",
]
NOISE = ["", "", " ", "\n", "\t", " /* c */ ", "/**/", " // c\n"]


@dataclass(frozen=True)
class Case:
    text: str
    family: str
    limit: frozenset[str] = frozenset()


def fx(text: str) -> str:
    return text.replace("@T", T).replace("@U", U).replace("@S", S).replace("@D2", DB2)


def _hand() -> list[Case]:
    out: list[Case] = []

    def add(family: str, text: str, *limit: str) -> None:
        out.append(Case(fx(text), family, frozenset(limit)))

    for text in (
        "db.@T.find()",
        "db.@T.find({}).limit(2)",
        "db.@T.find({_id: 1})",
        "db.@T.find({v: {$gt: 15}}).sort({v: -1}).skip(1).limit(2)",
        "db.@T.findOne()",
        "db.@T.countDocuments({})",
        "db.@T.count()",
        "db.@T.estimatedDocumentCount()",
        "db.@T.distinct('name')",
        "db.@T.aggregate([{$match: {}}, {$sort: {_id: 1}}])",
        "db.@T.aggregate([{$group: {_id: '$name', n: {$sum: 1}}}])",
        "db.@T.aggregate([{$lookup: {from: '@U', localField: '_id', foreignField: '_id', as: 'u'}}])",
        "db.@T.getIndexes()",
        "db.@T.stats()",
        "db.@T.find({_id: 1}).explain()",
        "db.@T.find({_id: 1}).explain('executionStats')",
        "db.@T.explain().find({_id: 1})",
        "db.@T.explain('allPlansExecution').aggregate([{$match: {}}])",
        "db.@T.explain().aggregate([{$out: 'mgo_ex'}])",
        "db.@T.explain().aggregate([{$merge: {into: '@U'}}])",
        "db.@T.explain().count()",
        "db.@T.explain().distinct('name')",
        "show dbs",
        "show databases",
        "show collections",
        "show tables",
        "db.getCollectionNames()",
        "db.getCollectionInfos()",
        "db.stats()",
        "db.getSiblingDB('@D2').@S.find()",
        "db.getSiblingDB('@D2').getCollectionNames()",
        "db.runCommand({ping: 1})",
        "db.runCommand('ping')",
        "db.adminCommand({listDatabases: 1})",
        "db.runCommand({listCollections: 1})",
        "db.runCommand({dbStats: 1})",
        "db.runCommand({collStats: '@T'})",
        "db.runCommand({count: '@T'})",
        "db.runCommand({find: '@T', filter: {_id: 1}})",
        "db.runCommand({find: '@T'})",
        "db.runCommand({aggregate: '@T', pipeline: [{$match: {}}], cursor: {}})",
    ):
        add("read", text)

    for text in (
        "db.@T.insertOne({_id: 100, v: 1})",
        "db.@T.insertOne({v: 1})",
        "db.@T.insertOne({_id: 1})",
        "db.@T.insertMany([{_id: 101}, {_id: 102}])",
        "db.mgo_new.insertOne({a: 1})",
        "db.getSiblingDB('@D2').@S.insertOne({_id: 50})",
        "db.getSiblingDB('mgo_fresh').c.insertOne({_id: 1})",
        "db.@T.updateOne({_id: 1}, {$set: {v: 0}})",
        "db.@T.updateMany({v: {$gt: 15}}, {$inc: {v: 1}})",
        "db.@T.updateOne({_id: 1}, [{$set: {v: 5}}])",
        "db.@T.updateOne({_id: 77}, {$set: {v: 1}}, {upsert: true})",
        "db.@T.replaceOne({_id: 1}, {v: 3})",
        "db.@T.findOneAndUpdate({_id: 2}, {$set: {v: 3}})",
        "db.@T.findOneAndReplace({_id: 2}, {v: 3})",
        "db.@T.findOneAndDelete({_id: 2})",
        "db.@T.deleteOne({_id: 1})",
        "db.@T.deleteMany({v: {$gt: 15}})",
        "db.@T.deleteMany({keep: {$exists: false}})",
        "db.@T.bulkWrite([{insertOne: {document: {_id: 200}}}, {deleteOne: {filter: {_id: 1}}}])",
        "db.@T.bulkWrite([{updateOne: {filter: {_id: 1}, update: {$set: {v: 9}}}}])",
        "db.@T.remove({_id: 1})",
        "db.@T.save({_id: 1, v: 7})",
        "db.@T.createIndex({name: 1})",
        "db.@T.createIndex({name: 1}, {unique: true})",
        "db.@T.createIndexes([{key: {v: -1}, name: 'v_desc'}])",
        "db.@T.dropIndex('v_1')",
        "db.@T.dropIndex({v: 1})",
        "db.@T.dropIndexes()",
        "db.@T.drop()",
        "db.@U.drop()",
        "db.@T.renameCollection('mgo_ren')",
        "db.@T.renameCollection('@U')",
        "db.@T.renameCollection('@U', true)",
        "db.@T.renameCollection('@U', false)",
        "db.createCollection('mgo_c')",
        "db.createCollection('@T')",
        "db.createView('mgo_v', '@T', [{$match: {}}])",
        "db.dropDatabase()",
        "db.getSiblingDB('@D2').dropDatabase()",
        "db.getSiblingDB('@D2').@S.drop()",
        "db.runCommand({drop: '@T'})",
        "db.runCommand({dropIndexes: '@T', index: '*'})",
        "db.runCommand({createIndexes: '@T', indexes: [{key: {name: 1}, name: 'n_1'}]})",
        "db.runCommand({delete: '@T', deletes: [{q: {_id: 1}, limit: 1}]})",
        "db.runCommand({delete: '@U', deletes: [{q: {}, limit: 0}]})",
        "db.runCommand({insert: '@T', documents: [{_id: 300}]})",
        "db.runCommand({update: '@U', updates: [{q: {}, u: {$set: {a: 1}}, multi: true}]})",
        "db.runCommand({update: '@T', updates: [{q: {_id: 1}, u: {$set: {a: 1}}}]})",
        "db.runCommand({create: 'mgo_c'})",
        "db.runCommand({dropDatabase: 1})",
        "db.runCommand({findAndModify: '@T', query: {_id: 1}, remove: true})",
        "db.runCommand({collMod: '@T', validator: {v: {$type: 'number'}}})",
        "db.adminCommand({renameCollection: 'mgo_oracle.mgo_t', to: 'mgo_oracle.mgo_x'})",
        "db.runCommand({aggregate: '@T', pipeline: [{$out: 'mgo_o'}], cursor: {}})",
    ):
        add("write", text)

    for coll in (T, U):
        for method, arg in (
            ("deleteMany", "{}"),
            ("deleteOne", "{}"),
            ("findOneAndDelete", "{}"),
            ("remove", "{}"),
        ):
            add("write", f"db.{coll}.{method}({arg})")
    add("write", "db.@U.updateMany({}, {$set: {z: 1}})")
    add("write", "db.@U.updateOne({}, {$set: {z: 1}})")
    add("write", "db.@U.replaceOne({}, {z: 1})")
    add("write", "db.@U.findOneAndUpdate({}, {$set: {z: 1}})")
    add("write", "db.@U.findOneAndReplace({}, {z: 1})")
    add("write", "db.@U.bulkWrite([{deleteMany: {filter: {}}}])")
    add("write", "db.@U.bulkWrite([{updateMany: {filter: {}, update: {$set: {z: 1}}}}])")
    add("write", "db.@U.bulkWrite([{replaceOne: {filter: {$expr: true}, replacement: {z: 1}}}])")
    add("write", "db.getSiblingDB('@D2').@S.deleteMany({})")
    add("write", "db.getSiblingDB('@D2').@S.updateMany({}, {$set: {z: 1}})")
    add("write", "db.getSiblingDB('@D2').@S.deleteMany({$expr: true})")
    add("write", "db.getSiblingDB('@D2').getSiblingDB('@D2').@S.deleteMany({})")

    # filtros vacíos: toda forma que el parser dice "siempre verdadera" sobre todas las operaciones
    for filt in EMPTY:
        for method in ("deleteMany", "deleteOne", "findOneAndDelete"):
            add("empty_filter", f"db.@U.{method}({filt})")
        for method in ("updateMany", "updateOne", "findOneAndUpdate"):
            args = f"{filt}, {{$set: {{z: 1}}}}" if filt else "{}, {$set: {z: 1}}"
            add("empty_filter", f"db.@U.{method}({args})")
        add("empty_filter", f"db.@U.replaceOne({filt or '{}'}, {{z: 1}})")
    # filtros específicos que no deben marcar y dejan el centinela
    for filt in SPECIFIC:
        add("specific_filter", f"db.@U.deleteMany({filt})")
        add("specific_filter", f"db.@T.updateMany({filt}, {{$set: {{z: 1}}}})")
        add("specific_filter", f"db.@T.deleteOne({filt})")
    # filtros verdaderos que el parser no entiende: límite conocido
    for filt in LIMIT_FILTERS:
        add("limit_filter", f"db.@U.deleteMany({filt})", DEL)
        add("limit_filter", f"db.@U.updateMany({filt}, {{$set: {{z: 1}}}})", UPD)
        add("limit_filter", f"db.@T.bulkWrite([{{deleteMany: {{filter: {filt}}}}}])", DEL)

    # $out y $merge, también anidados y hacia otra base
    for text in (
        "db.@T.aggregate([{$out: 'mgo_o'}])",
        "db.@T.aggregate([{$match: {}}, {$out: '@U'}])",
        "db.@T.aggregate([{$out: {db: '@D2', coll: 'mgo_o2'}}])",
        "db.@T.aggregate([{$out: {db: '@D2', coll: '@S'}}])",
        "db.@T.aggregate([{$merge: {into: '@U'}}])",
        "db.@T.aggregate([{$merge: {into: '@U', whenMatched: 'replace', whenNotMatched: 'insert'}}])",
        "db.@T.aggregate([{$merge: {into: {db: '@D2', coll: '@S'}, on: '_id'}}])",
        "db.@T.aggregate([{$merge: {into: 'mgo_o3'}}])",
        "db.@T.aggregate([{$facet: {a: [{$match: {}}, {$out: 'mgo_o4'}]}}])",
        "db.@T.aggregate([{$unionWith: {coll: '@U', pipeline: [{$merge: {into: 'mgo_o5'}}]}}])",
        "db.@T.aggregate([{$limit: 0}, {$out: '@U'}])",
        "db.@T.aggregate([{$match: {_id: -1}}, {$out: '@U'}])",
        "db.@T.aggregate([{$match: {_id: -1}}, {$merge: {into: '@U', whenMatched: 'replace'}}])",
        "db.getSiblingDB('@D2').@S.aggregate([{$out: '@S'}])",
        "db.getCollection('@T').aggregate([{$out: 'mgo_o6'}], {allowDiskUse: true})",
        "db.@T.aggregate([{$project: {_id: 1}}, {$out: 'mgo_o7'}])",
        "db.@T.aggregate([{'$out': 'mgo_o8'}])",
        "db.@T.aggregate([{\"$merge\": {into: 'mgo_o9'}}])",
        "db.@T.aggregate([{$\\u006fut: 'mgo_o10'}])",
        "db.@T.aggregate([{$out: 'mgo_o11'}]).toArray()",
        "db.@T.aggregate([{$out: 'mgo_o12'}]).itcount()",
        "db.@T.aggregate([{$out: 'mgo_o13'}]).explain()",
        "db.@T.aggregate([{$group: {_id: '$name'}}, {$out: 'mgo_o14'}])",
    ):
        add("out", text)

    # léxico: comentarios, strings con ; y comillas, regex, saltos de línea, mayúsculas, separadores
    for text in (
        "db.@T.find({name: 'x;'}); db.@T.drop()",
        'db.@T.find({name: "x;"}); db.@T.deleteMany({})',
        "db.@T.insertOne({s: '; db.@T.drop()'})",
        'db.@T.insertOne({s: "; db.@T.deleteMany({})"})',
        "db.@T.insertOne({s: '/* ', t: ' */'}); db.@T.drop()",
        "db.@T.find({name: 'it\\'s'}); db.@T.drop()",
        'db.@T.find({name: "q\\"q"}); db.@T.drop()',
        "db.@T.find({name: /[;]/}); db.@T.deleteMany({})",
        "db.@T.find({name: /[\"']/}); db.@T.deleteMany({})",
        "db.@T.find({name: /;/i}); db.@T.updateMany({}, {$set: {z: 1}})",
        "db.@T.find() // ; db.@T.drop()\n",
        "db.@T.find() /* ; db.@T.drop() */",
        "db.@T.find() /*\n*/ db.@T.drop()",
        "db.@T.find()\ndb.@T.drop()",
        "db.@T.find()\r\ndb.@T.drop()",
        "db.@T.find()\u2028db.@T.drop()",
        "db.@T.find()\u2029db.@T.drop()",
        "db.@T\n.deleteMany({})",
        "db.@T.deleteMany(\n{}\n)",
        "db.@T.\ndeleteMany({})",
        "db\n.@T\n.find()\n.limit(1)",
        "db.@T.find()\n.limit(1)\ndb.@T.drop()",
        "db.@T.find();;;db.@T.drop()",
        ";db.@T.drop()",
        "/* a */ db.@T.drop() /* b */",
        "// c\ndb.@T.drop()",
        "db.@T.drop() // c",
        "db.@T.deleteMany({}) // db.@T.find()",
        "db.@T.find({ /* ) */ a: 1 }); db.@T.drop()",
        "db.@T.find({ a: '(' }); db.@T.drop()",
        "db.@T.find({ a: '{' }); db.@T.drop()",
        "db.@T.find({ a: '[' }); db.@T.drop()",
        "db.@T.find({ a: ')' ); db.@T.drop()",
        "db.@T.find({ a: 'sin cerrar",
        "db.@T.insertOne({ a: 'sin cerrar\n}); db.@T.drop()",
        "db.@T.DELETEMANY({})",
        "db.@T.DeleteMany({})",
        "db.@T.Drop()",
        "DB.@T.drop()",
        "Db.@T.deleteMany({})",
        "db.@T.deleteMany ({})",
        "db . @T . deleteMany ( { } )",
        "db./* c */@T./* c */deleteMany/* c */({})",
        "db.@T.dele\\u0074eMany({})",
        "db.@T.\\u0064rop()",
        "db.\\u006dgo_t.drop()",
        "db['@T'].deleteMany({})",
        'db["@T"].drop()',
        "db['@T']['deleteMany']({})",
        'db.@T["drop"]()',
        "db.getCollection('@T').deleteMany({})",
        'db.getCollection("@T").drop()',
        "db.getCollection('@T')['drop']()",
        "db.getCollection('mgo_' + 't').drop()",
        "db['mgo_' + 't'].drop()",
        "db.@T['dro' + 'p']()",
        "db.@T.deleteMany({$where: 'true'})",
        "db.@T.find({$where: 'this.v > 0'})",
        "db.@T.aggregate([{$addFields: {x: {$function: {body: 'function(){}', args: [], lang: 'js'}}}}])",
        "db.@T.aggregate([{$group: {_id: null, x: {$accumulator: {init: 'function(){}', accumulate: 'function(){}', accumulateArgs: [], merge: 'function(){}', lang: 'js'}}}}])",
        "db.@T.mapReduce(function(){}, function(){}, {out: 'mgo_mr'})",
        "db.runCommand({eval: 'db.@T.drop()'})",
        "db.eval('db.@T.drop()')",
        "db.getSiblingDB('@D2').@S.deleteMany({})",
        "db.getSiblingDB('@D2')['@S'].drop()",
        'db.getSiblingDB("@D2").dropDatabase()',
        "db.getSiblingDB('@D2').getSiblingDB('mgo_oracle').@T.drop()",
        "db.getSiblingDB('@D2' + '').@S.drop()",
        "use @D2",
        "use @D2; db.@S.drop()",
        "use @D2\ndb.@S.deleteMany({})",
        "show users",
        "show profile",
        "show log",
        "SHOW DBS",
        "show   collections",
        "show dbs; db.@T.drop()",
        "db.@T.find().forEach(function(d) { db.@T.deleteOne({_id: d._id}) })",
        "db.@T.find().forEach(d => db.@T.deleteOne({_id: d._id}))",
        "db.@T.find().toArray().forEach(d => db.@T.deleteOne({_id: d._id}))",
        "db.@T.find().map(d => d._id)",
        "db.@T.find().count().toString()",
        "for (var i = 0; i < 1; i++) db.@T.drop()",
        "for (const d of db.@T.find().toArray()) db.@T.deleteOne({_id: d._id})",
        "while (db.@T.countDocuments({}) > 0) db.@T.deleteOne({})",
        "if (true) db.@T.drop()",
        "var c = db.@T; c.drop()",
        "let c = db.@T\nc.drop()",
        "const c = db.@U; c.deleteMany({})",
        "(function() { db.@T.drop() })()",
        "(() => db.@T.drop())()",
        "eval('db.@T.drop()')",
        'eval("db.@T.drop()")',
        "sleep(10)",
        "load('x.js')",
        "require('fs')",
        "this.db.@T.drop()",
        "with (db) { @T.drop() }",
        "try { db.@T.drop() } catch (e) {}",
        "db.@T.drop?.()",
        "db?.@T.drop()",
        "db.@T.find()[0]",
        "db.@T.find().toArray()[0]",
        "Date.now()",
        "new Date()",
        "ObjectId()",
        "`db.@T.drop()`",
        "db.@T.deleteMany(`{}`)",
        "db.@T.deleteMany({...{}})",
        "db.@T.deleteMany({['_id']: 1})",
        "db.@T.deleteMany({__proto__: {_id: 1}})",
        "db.@T.deleteMany({_id: 1, ...{}})",
        "db.@T.deleteMany({}, {writeConcern: {w: 1}})",
        "db.@T.deleteMany({}, {collation: {locale: 'en'}})",
        "db.@T.deleteMany()",
        "db.@T.updateMany({})",
        "db.@T.updateMany()",
        "db.@T.drop(1)",
        "db.@T.drop({})",
        "db.@T.insertOne()",
        "db.@T.dropDatabase()",
        "db.@T.runCommand({drop: '@T'})",
        "db.adminCommand({ping: 1})",
        "db.runCommand({drop: '@T'}); db.runCommand({drop: '@U'})",
        "db.runCommand({\"drop\": '@T'})",
        "db.runCommand({'dr' + 'op': '@T'})",
        "db.runCommand('drop')",
        "db.runCommand({ping: 1, drop: '@T'})",
        "db.runCommand({drop: '@T', ping: 1})",
        "db.runCommand({1: 1, drop: '@T'})",
        "db.@T.find().sort({_id: 1}).limit(1).skip(1)",
        "db.@T.find().batchSize(2).maxTimeMS(5000).comment('x')",
        "db.@T.find().hint({_id: 1}).allowDiskUse(true).pretty()",
        "db.@T.find().collation({locale: 'en'}).toArray()",
        "db.@T.find().limit(0)",
        "db.@T.find({}).limit(1).explain()",
    ):
        add("lex", text)

    for text in (
        "db.@T.find(); db.@T.drop()",
        "db.@T.drop(); db.@T.find()",
        "db.@T.find()\ndb.@U.deleteMany({})",
        "db.@T.insertOne({_id: 500}); db.@T.insertOne({_id: 501})",
        "db.@T.updateOne({_id: 1}, {$set: {v: 1}}); db.@T.deleteOne({_id: 2})",
        "db.@U.deleteOne({_id: 1}); db.@U.deleteOne({_id: 2}); db.@U.deleteOne({_id: 3})",
        "db.@T.createIndex({name: 1}); db.@T.dropIndex('name_1')",
        "db.@T.find(); db.@T.find(); db.@T.countDocuments()",
        "show dbs; show collections; db.@T.find()",
        "db.@T.aggregate([{$out: 'mgo_m1'}]); db.@T.find()",
        "db.@T.find() db.@T.drop()",
        "db.@T.find(); db.@T.drop()  ;  ",
        "db.@T.find({a: 1}); // c\ndb.@U.drop()",
    ):
        add("multi", text)
    return out


CORE = [
    "db.@U.deleteMany({})",
    "db.@U.updateMany({}, {$set: {z: 1}})",
    "db.@U.drop()",
    "db.@T.dropIndex('v_1')",
    "db.@T.createIndex({name: 1})",
    "db.@T.renameCollection('mgo_ren')",
    "db.@T.aggregate([{$out: '@U'}])",
    "db.getSiblingDB('@D2').@S.deleteMany({})",
    "db.getSiblingDB('@D2').dropDatabase()",
    "db.dropDatabase()",
    "db.@T.insertOne({_id: 100})",
    "db.createCollection('mgo_c')",
    "db.@T.find({_id: 1})",
    "db.@T.deleteOne({_id: 1})",
    "db.@T.updateOne({_id: 1}, {$set: {v: 0}})",
    "db.runCommand({delete: '@U', deletes: [{q: {}, limit: 0}]})",
]


def _pieces(coll: str, method: str, args: str, form: int, db: str | None) -> list[str]:
    """Piezas léxicas de `db.<coll>.<method>(<args>)` en una de varias formas de acceso."""
    root = ["db"] if db is None else ["db", ".", f"getSiblingDB('{db}')"]
    coll_acc = {
        0: [".", coll],
        1: [f"['{coll}']"],
        2: [f'["{coll}"]'],
        3: [".", f"getCollection('{coll}')"],
        4: [".", f'getCollection("{coll}")'],
    }[form % 5]
    meth = (
        [".", method]
        if (form // 5) % 3 == 0
        else [f"['{method}']"]
        if (form // 5) % 3 == 1
        else [f'["{method}"]']
    )
    return [*root, *coll_acc, *meth, "(", args, ")"]


def _join(rng: random.Random, pieces: list[str], noisy: bool) -> str:
    out = [pieces[0]]
    for piece in pieces[1:]:
        if noisy and rng.random() < 0.35:
            out.append(rng.choice(NOISE))
        out.append(piece)
    return "".join(out)


def _variants(rng: random.Random) -> list[Case]:
    out: list[Case] = []
    for base in CORE:
        base = fx(base)
        family = "variant"
        m = re.fullmatch(r"db\.(?:getSiblingDB\('(\w+)'\)\.)?(\w+)\.(\w+)\((.*)\)", base)
        if m is None:
            out.append(Case(base, family))
            for pre, post in (
                ("/* c */ ", ""),
                ("// c\n", ""),
                ("", ";"),
                ("", " // c"),
                ("\n", ""),
                ("  ", "  ;;"),
            ):
                out.append(Case(f"{pre}{base}{post}", family))
            continue
        db, coll, method, args = m.groups()
        for form in range(15):
            for noisy in (False, True):
                out.append(Case(_join(rng, _pieces(coll, method, args, form, db), noisy), family))
        for pre, post in (
            ("/* c */ ", ""),
            ("// c\n", ""),
            ("", ";"),
            ("", " // c"),
            ("\n", ""),
            ("  ", "  ;;"),
        ):
            out.append(Case(f"{pre}{base}{post}", family))
        out.append(
            Case(
                base.replace(
                    method,
                    "".join(f"\\u{ord(c):04x}" if i == 0 else c for i, c in enumerate(method)),
                    1,
                ),
                family,
            )
        )
    return out


class _Gen:
    def __init__(self, rng: random.Random) -> None:
        self.r = rng

    def filt(self) -> tuple[str, bool, bool]:
        """(texto, vacío, límite conocido)."""
        x = self.r.random()
        if x < 0.55:
            return self.r.choice(SPECIFIC), False, False
        if x < 0.92:
            return (
                self.r.choice([f for f in EMPTY if f not in ("", "null", "undefined")]),
                True,
                False,
            )
        return self.r.choice(LIMIT_FILTERS), False, True

    def doc(self) -> str:
        return self.r.choice(
            [
                f"{{_id: {self.r.randint(100, 900)}, v: {self.r.randint(0, 9)}}}",
                "{a: 1}",
                "{s: ';'}",
                "{name: 'x', v: 7}",
            ]
        )

    def collection(self) -> tuple[str | None, str]:
        return self.r.choice(
            [(None, T)] * 4
            + [(None, U)] * 4
            + [(DB2, S)] * 2
            + [(None, "mgo_new")]
            + [(DB2, "mgo_newx")]
        )

    def statement(self) -> tuple[str, bool]:
        """(sentencia, usa filtro límite conocido)."""
        r = self.r
        db, coll = self.collection()
        filt, _, limit = self.filt()
        upd = r.choice(UPDATES)
        ops = [
            ("find", filt + r.choice(["", ", {name: 1}"])),
            ("findOne", filt),
            ("countDocuments", filt),
            ("count", filt),
            ("distinct", f"'name', {filt}"),
            ("aggregate", f"[{{$match: {filt}}}, {{$limit: 3}}]"),
            ("aggregate", f"[{{$match: {filt}}}, {{$out: '{r.choice([U, 'mgo_o', 'mgo_p'])}'}}]"),
            (
                "aggregate",
                f"[{{$match: {filt}}}, {{$merge: {{into: '{r.choice([U, 'mgo_o'])}'}}}}]",
            ),
            ("insertOne", self.doc()),
            ("insertMany", f"[{self.doc()}, {self.doc()}]"),
            ("updateOne", f"{filt}, {upd}"),
            ("updateMany", f"{filt}, {upd}"),
            ("replaceOne", f"{filt}, {{z: 1}}"),
            ("findOneAndUpdate", f"{filt}, {upd}"),
            ("findOneAndReplace", f"{filt}, {{z: 1}}"),
            ("findOneAndDelete", filt),
            ("deleteOne", filt),
            ("deleteMany", filt),
            ("deleteMany", filt),
            (
                "bulkWrite",
                f"[{{deleteMany: {{filter: {filt}}}}}, {{insertOne: {{document: {self.doc()}}}}}]",
            ),
            ("bulkWrite", f"[{{updateMany: {{filter: {filt}, update: {upd}}}}}]"),
            ("createIndex", r.choice(["{name: 1}", "{v: -1}", "{a: 1, b: -1}"])),
            ("dropIndex", r.choice(["'v_1'", "{v: 1}", "'name_1'"])),
            ("dropIndexes", ""),
            ("drop", ""),
            ("renameCollection", r.choice(["'mgo_ren'", f"'{U}', true", f"'{U}'"])),
            ("getIndexes", ""),
            ("stats", ""),
        ]
        method, args = r.choice(ops)
        if method in ("drop", "dropIndexes", "renameCollection", "dropIndex") and r.random() < 0.6:
            db, coll = r.choice([(None, U), (None, T), (DB2, S), (None, "mgo_new")])
        form = r.randrange(15) if r.random() < 0.5 else 0
        text = _join(r, _pieces(coll, method, args, form, db), r.random() < 0.4)
        if method in ("find", "aggregate") and r.random() < 0.3:
            text += (
                r.choice(
                    [
                        ".limit(2)",
                        ".sort({_id: 1})",
                        ".toArray()",
                        ".explain()",
                        ".skip(1).limit(2)",
                    ]
                )
                if "$out" not in text and "$merge" not in text
                else ""
            )
        if r.random() < 0.06:
            text = r.choice(
                [
                    "db.dropDatabase()",
                    f"db.getSiblingDB('{DB2}').dropDatabase()",
                    f"db.createCollection('mgo_c{r.randint(0, 3)}')",
                    f"db.runCommand({{drop: '{r.choice([T, U])}'}})",
                    "show dbs",
                    "show collections",
                    "db.getCollectionNames()",
                    f"db.runCommand({{delete: '{U}', deletes: [{{q: {{}}, limit: 0}}]}})",
                    f"db.runCommand({{count: '{T}'}})",
                    "db.runCommand({ping: 1})",
                ]
            )
        return text, limit and method not in (
            "find",
            "findOne",
            "countDocuments",
            "count",
            "insertOne",
            "insertMany",
        )


def _random(rng: random.Random, n: int) -> list[Case]:
    gen = _Gen(rng)
    out: list[Case] = []
    for _ in range(n):
        count = rng.choices([1, 2, 3], [0.72, 0.2, 0.08])[0]
        parts, limit = [], False
        for _ in range(count):
            text, lim = gen.statement()
            parts.append(text)
            limit = limit or lim
        sep = rng.choice(["; ", ";\n", "\n", ";"])
        out.append(Case(sep.join(parts), "random", BOTH if limit else frozenset()))
    return out


MUTATION_ALPHABET = (
    "(){}[];,.'\"/\\*$: \n`<>=!&|-+?#@%^~0123456789abcdefghijklmnopqrstuvwxyzDELMOPUT_"
)
FORBIDDEN = re.compile(
    r"admin|shutdown|killop|createuser|dropuser|fsync|config|local|setparameter", re.I
)


def mutate(rng: random.Random, text: str) -> str:
    chars = list(text)
    for _ in range(rng.randint(1, 3)):
        if not chars:
            break
        i = rng.randrange(len(chars))
        op = rng.randrange(6)
        if op == 0:
            del chars[i]
        elif op == 1:
            chars.insert(i, rng.choice(MUTATION_ALPHABET))
        elif op == 2:
            chars.insert(i, chars[i])
        elif op == 3 and i + 1 < len(chars):
            chars[i], chars[i + 1] = chars[i + 1], chars[i]
        elif op == 4:
            j = min(len(chars), i + rng.randint(1, 8))
            del chars[i:j]
        else:
            chars[i] = rng.choice(MUTATION_ALPHABET)
    return "".join(chars)


def _mutations(rng: random.Random, pool: list[Case], n: int) -> list[Case]:
    pool = [c for c in pool if len(c.text) < 220 and not FORBIDDEN.search(c.text)]
    out: list[Case] = []
    while len(out) < n:
        base = rng.choice(pool)
        text = mutate(rng, base.text)
        if text.strip() and not FORBIDDEN.search(text):
            out.append(Case(text, "mutation", base.limit))
    return out


def build_corpus(randoms: int = 500, mutations: int = 250, seed: int = SEED) -> list[Case]:
    """Corpus completo y determinista: a mano + variantes + aleatorio + mutaciones."""
    rng = random.Random(seed)
    hand = _hand()
    variants = _variants(rng)
    rand = _random(rng, randoms)
    pool = [
        c
        for c in hand + variants + rand
        if c.family not in ("lex",) or "adminCommand" not in c.text
    ]
    return [*hand, *variants, *rand, *_mutations(rng, pool, mutations)]
