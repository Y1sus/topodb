# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Genera el corpus de MongoDB (corpus_mongo/*.toml) con expectativas escritas a mano.
# ruff: noqa: E501
from __future__ import annotations

from pathlib import Path

import tomli_w

HERE = Path(__file__).parent
CORPUS = HERE / "corpus_mongo"
HEADER = "# Autor: Jesús Montalvo | jmontalvo_m@outlook.com\n# {}\n"

CATALOGS = {
    "tienda": {
        "default": "app",
        "db": {
            "app": {
                "users": ["_id", "name", "email", "age", "e-mail", "mi campo"],
                "orders": ["_id", "total", "user_id"],
                "audit.log": ["_id", "ts"],
                "mi-coleccion": ["_id"],
            },
            "otra": {"events": ["_id", "kind", "at"]},
        },
    },
    "vacio": {"default": "vacia", "db": {"vacia": {}}},
}

USERS = ["_id", "name", "email", "age", '"e-mail"', '"mi campo"']
FILTER_TOP = ["$and", "$or", "$nor", "$expr", "$text", "$comment"]
COLL_ALL = [
    "find", "findOne", "aggregate", "countDocuments", "distinct", "insertOne", "insertMany",
    "updateOne", "updateMany", "deleteOne", "deleteMany", "replaceOne", "findOneAndUpdate",
    "findOneAndReplace", "findOneAndDelete", "count", "estimatedDocumentCount", "createIndex",
    "createIndexes", "getIndexes", "dropIndex", "dropIndexes", "renameCollection", "stats",
    "explain", "drop",
]  # fmt: skip
CURSOR_ALL = [
    "sort", "limit", "skip", "projection", "project", "hint", "collation", "maxTimeMS",
    "batchSize", "comment", "allowDiskUse", "pretty", "toArray", "explain", "count", "size",
    "itcount",
]  # fmt: skip
DB_ALL = [
    "getCollection", "getSiblingDB", "runCommand", "adminCommand", "getCollectionNames",
    "getCollectionInfos", "stats", "createCollection", "dropDatabase",
]  # fmt: skip
BAN = ["$where", "$function", "$accumulator", "$out", "$merge"]
U = "db.users."

# (texto con `|`, modo, esperado, catálogo)
RAW: list[tuple[str, str, list[str], str]] = [
    # inicio de sentencia
    ("|", "ordered", ["db", "show"], "tienda"),
    ("d|", "top1", ["db"], "tienda"),
    ("sh|", "top1", ["show"], "tienda"),
    ("x|", "empty", [], "tienda"),
    ("SELECT |", "empty", [], "tienda"),
    ("select * from |", "empty", [], "tienda"),
    ("use |", "empty", [], "tienda"),
    ("show |", "set", ["dbs", "collections", "databases", "tables"], "tienda"),
    ("show c|", "top1", ["collections"], "tienda"),
    ("show d|", "ordered", ["dbs", "databases"], "tienda"),
    ("show dbs |", "empty", [], "tienda"),
    ("show dbs\n|", "ordered", ["db", "show"], "tienda"),
    ("show dbs\nshow |", "set", ["dbs", "collections", "databases", "tables"], "tienda"),
    ("db.a.find();|", "ordered", ["db", "show"], "tienda"),
    ("db.a.find(); db.|", "contains", ["users"], "tienda"),
    ("// c\ndb.|", "contains", ["users"], "tienda"),
    ("/* x */ sh|", "top1", ["show"], "tienda"),
    ("db.users.find({a:1})\ndb.o|", "top1", ["orders"], "tienda"),
    ("show dbs; db.users.fi|", "top1", ["find"], "tienda"),
    # nivel base
    ("db.|", "ordered", ["users", "orders", "audit.log"], "tienda"),
    ("db.|", "absent", ["mi-coleccion", "bulkWrite", "eval", "getName", "version", "hello"], "tienda"),
    ("db.|", "contains", DB_ALL, "tienda"),
    ("db.us|", "top1", ["users"], "tienda"),
    ("db.ord|", "top1", ["orders"], "tienda"),
    ("db.audit|", "top1", ["audit.log"], "tienda"),
    ("db.getS|", "top1", ["getSiblingDB"], "tienda"),
    ("db.run|", "top1", ["runCommand"], "tienda"),
    ("db.admin|", "top1", ["adminCommand"], "tienda"),
    ("db.getC|", "ordered", ["getCollection", "getCollectionNames", "getCollectionInfos"], "tienda"),
    ("db.drop|", "top1", ["dropDatabase"], "tienda"),
    ("db . us|", "top1", ["users"], "tienda"),
    ('db.getSiblingDB("otra").|', "ordered", ["events"], "tienda"),
    ('db.getSiblingDB("otra").e|', "top1", ["events"], "tienda"),
    ('db.getSiblingDB("nada").|', "absent", ["users", "events"], "tienda"),
    ('db.getSiblingDB("nada").|', "contains", ["getCollection"], "tienda"),
    ('db.getSiblingDB("otra").getSiblingDB("app").|', "contains", ["users"], "tienda"),
    ("db.getSiblingDB(otra).|", "empty", [], "tienda"),
    ("db.getCollectionNames().|", "empty", [], "tienda"),
    ("db.runCommand({ping: 1}).|", "empty", [], "tienda"),
    ("db.stats().|", "empty", [], "tienda"),
    ("db.|", "absent", ["users"], "vacio"),
    # métodos de colección
    (U + "|", "ordered", ["find", "findOne", "aggregate", "countDocuments", "distinct"], "tienda"),
    (U + "|", "contains", COLL_ALL, "tienda"),
    (U + "|", "absent", ["bulkWrite", "remove", "mapReduce", "forEach", "collMod", "users", *BAN], "tienda"),
    (U + "fi|", "ordered", ["find", "findOne", "findOneAndUpdate", "findOneAndReplace", "findOneAndDelete"], "tienda"),
    (U + "ag|", "top1", ["aggregate"], "tienda"),
    (U + "cou|", "ordered", ["countDocuments", "count"], "tienda"),
    (U + "ins|", "ordered", ["insertOne", "insertMany"], "tienda"),
    (U + "upd|", "ordered", ["updateOne", "updateMany"], "tienda"),
    (U + "del|", "ordered", ["deleteOne", "deleteMany"], "tienda"),
    (U + "drop|", "ordered", ["drop", "dropIndex", "dropIndexes"], "tienda"),
    (U + "explain|", "top1", ["explain"], "tienda"),
    (U + "getI|", "top1", ["getIndexes"], "tienda"),
    (U + "rename|", "top1", ["renameCollection"], "tienda"),
    (U + "create|", "ordered", ["createIndex", "createIndexes"], "tienda"),
    (U + "bulk|", "absent", ["bulkWrite"], "tienda"),
    (U + "rem|", "absent", ["remove"], "tienda"),
    (U + "forE|", "absent", ["forEach"], "tienda"),
    ("db.audit.log.|", "contains", ["find"], "tienda"),
    ('db.getCollection("users").|', "contains", ["find", "aggregate"], "tienda"),
    ('db.getCollection("users").fi|', "top1", ["find"], "tienda"),
    ('db["users"].|', "contains", ["find"], "tienda"),
    ("db['audit.log'].|", "contains", ["find"], "tienda"),
    ("db.getSiblingDB('otra').events.|", "contains", ["find"], "tienda"),
    # explain
    (U + "explain().|", "set", ["find", "aggregate", "count", "distinct"], "tienda"),
    (U + "explain('executionStats').|", "set", ["find", "aggregate", "count", "distinct"], "tienda"),
    (U + "explain().co|", "top1", ["count"], "tienda"),
    (U + "explain().find({}).|", "contains", ["sort", "limit", "skip", "projection", "hint", "toArray", "pretty"], "tienda"),
    (U + "explain().find({}).|", "absent", ["count", "size", "itcount", "explain", "min", "max"], "tienda"),
    (U + "explain().aggregate([]).|", "set", ["toArray", "pretty"], "tienda"),
    (U + "explain().findOne({}).|", "empty", [], "tienda"),
    (U + "explain().distinct('a').|", "empty", [], "tienda"),
    # cursor
    (U + "find({}).|", "ordered", ["sort", "limit", "skip", "projection", "project"], "tienda"),
    (U + "find({}).|", "contains", CURSOR_ALL, "tienda"),
    (U + "find({}).|", "absent", ["min", "max", "forEach", "map", "filter", "next", "hasNext", "sleep"], "tienda"),
    (U + "find({}).so|", "top1", ["sort"], "tienda"),
    (U + "find().li|", "top1", ["limit"], "tienda"),
    (U + "find({a: 1}).sort({a: 1}).lim|", "top1", ["limit"], "tienda"),
    (U + "find({}).pretty().|", "contains", ["sort"], "tienda"),
    (U + "find({}).toArray().|", "empty", [], "tienda"),
    (U + "find({}).count().|", "empty", [], "tienda"),
    (U + "find({}).size().|", "empty", [], "tienda"),
    (U + "find({}).itcount().|", "empty", [], "tienda"),
    (U + "find({}).explain().|", "empty", [], "tienda"),
    (U + "findOne({}).|", "empty", [], "tienda"),
    (U + "insertOne({a: 1}).|", "empty", [], "tienda"),
    (U + "countDocuments({}).|", "empty", [], "tienda"),
    (U + "aggregate([]).|", "set", ["toArray", "pretty", "explain"], "tienda"),
    (U + "aggregate([{$match: {a: 1}}]).|", "set", ["toArray", "pretty", "explain"], "tienda"),
    (U + "aggregate([]).s|", "empty", [], "tienda"),
    (U + "find({})\n  .sort({a: 1})\n  .|", "contains", ["limit"], "tienda"),
    (U + "find({})\n.|", "contains", ["sort"], "tienda"),
    (U + "find({})\n|", "ordered", ["db", "show"], "tienda"),
    # claves de filtro
    (U + "find({|", "ordered", ["_id", "name", "email", "age"], "tienda"),
    (U + "find({|", "contains", ['"e-mail"', '"mi campo"', *FILTER_TOP], "tienda"),
    (U + "find({|", "absent", [*BAN, "$gt", "$match"], "tienda"),
    (U + "find({na|", "top1", ["name"], "tienda"),
    (U + 'find({"na|', "empty", [], "tienda"),
    (U + "find({name: 1, |", "contains", ["email"], "tienda"),
    (U + "find({ ag|", "top1", ["age"], "tienda"),
    (U + "find({e|", "ordered", ["email", '"e-mail"'], "tienda"),
    (U + "find({$|", "set", FILTER_TOP, "tienda"),
    (U + "find({$o|", "top1", ["$or"], "tienda"),
    (U + "find({$wh|", "empty", [], "tienda"),
    (U + "find({$fu|", "empty", [], "tienda"),
    (U + "find({name: |", "empty", [], "tienda"),
    (U + "find({name |", "empty", [], "tienda"),
    (U + "find({name: 'ab|", "empty", [], "tienda"),
    (U + "find({age: {|", "ordered", ["$eq", "$gt", "$gte", "$lt"], "tienda"),
    (U + "find({age: {|", "contains", ["$in", "$exists", "$regex", "$not", "$elemMatch"], "tienda"),
    (U + "find({age: {|", "absent", ["_id", *BAN, "$and", "$match"], "tienda"),
    (U + "find({age: {$g|", "ordered", ["$gt", "$gte"], "tienda"),
    (U + "find({age: {$gt: 1, $l|", "ordered", ["$lt", "$lte"], "tienda"),
    (U + "find({age: {$in: [|", "empty", [], "tienda"),
    (U + "find({age: {$not: {|", "contains", ["$gt"], "tienda"),
    (U + "find({tags: {$elemMatch: {|", "contains", ["$gt", "$and"], "tienda"),
    (U + "find({tags: {$elemMatch: {|", "absent", ["_id", "name"], "tienda"),
    (U + "find({$or: [{|", "contains", ["name", "$and"], "tienda"),
    (U + "find({$or: [{a: 1}, {|", "contains", ["email"], "tienda"),
    (U + "find({$and: [{$or: [{|", "contains", ["name"], "tienda"),
    (U + "find({$or: [|", "empty", [], "tienda"),
    (U + "find({$expr: {|", "contains", ["$gt", "$eq", "$and"], "tienda"),
    (U + "find({$expr: {|", "absent", ["name", *BAN], "tienda"),
    (U + "find({$expr: {$and: [{|", "contains", ["$gt"], "tienda"),
    (U + "find({a: /x[/]y/, |", "contains", ["name"], "tienda"),
    (U + "find({a: 1 /* c */, |", "contains", ["name"], "tienda"),
    (U + "find({a: '}', |", "contains", ["name"], "tienda"),
    (U + "find({\n  name: 1,\n  |", "contains", ["email"], "tienda"),
    (U + "find({age: 1}).sort({age: -1}).limit(1); db.users.find({|", "contains", ["name"], "tienda"),
    (U + "find({/* ab|", "empty", [], "tienda"),
    (U + "find({ // ab|", "empty", [], "tienda"),
    (U + "find({a: /ab|", "empty", [], "tienda"),
    (U + "find({a: `x|", "empty", [], "tienda"),
    (U + "find({a: 1})}|", "empty", [], "tienda"),
    (U + "find({a: [}|", "empty", [], "tienda"),
    # proyección, sort, hint, índices y documentos
    (U + "find({}, {|", "set", USERS, "tienda"),
    (U + "find({}, {na|", "top1", ["name"], "tienda"),
    (U + "find({}, {}, {|", "empty", [], "tienda"),
    (U + "find({}).sort({|", "set", USERS, "tienda"),
    (U + "find({a: 1, b: {$gt: 3}}).sort({|", "set", USERS, "tienda"),
    (U + "find({}).projection({|", "set", USERS, "tienda"),
    (U + "find({}).hint({|", "set", USERS, "tienda"),
    (U + "find({}).limit({|", "empty", [], "tienda"),
    (U + "insertOne({|", "set", USERS, "tienda"),
    (U + "insertMany([{|", "set", USERS, "tienda"),
    (U + "insertMany([{a: 1}, {|", "set", USERS, "tienda"),
    (U + "createIndex({|", "set", USERS, "tienda"),
    (U + "replaceOne({a: 1}, {|", "set", USERS, "tienda"),
    (U + "findOne({|", "contains", ["name", "$or"], "tienda"),
    (U + "countDocuments({|", "contains", ["name", "$or"], "tienda"),
    (U + "distinct('a', {|", "contains", ["name", "$or"], "tienda"),
    (U + "deleteMany({|", "contains", ["name", "$or"], "tienda"),
    (U + "updateOne({|", "contains", ["name", "$or"], "tienda"),
    (U + "findOneAndUpdate({|", "contains", ["name"], "tienda"),
    (U + "findOneAndDelete({|", "contains", ["name"], "tienda"),
    # actualización
    (U + "updateOne({a: 1}, {|", "ordered", ["$set", "$unset", "$inc"], "tienda"),
    (U + "updateOne({a: 1}, {|", "absent", ["name", "$where", "$and"], "tienda"),
    (U + "updateOne({a: 1}, {$set: {|", "set", USERS, "tienda"),
    (U + "updateOne({a: 1}, {$inc: {a: 1}, $|", "contains", ["$set"], "tienda"),
    (U + "updateOne({a: 1}, {$s|", "ordered", ["$set", "$setOnInsert"], "tienda"),
    (U + "updateOne({a: 1}, [{|", "contains", ["$set", "$unset", "$project"], "tienda"),
    # bases y colecciones de otras bases
    ("db.getSiblingDB('otra').events.find({|", "ordered", ["_id", "kind", "at"], "tienda"),
    ("db.getCollection('orders').find({|", "ordered", ["_id", "total", "user_id"], "tienda"),
    ("db['orders'].find({|", "ordered", ["_id", "total", "user_id"], "tienda"),
    ("db.audit.log.find({|", "ordered", ["_id", "ts"], "tienda"),
    ("db.nada.find({|", "set", FILTER_TOP, "tienda"),
    ("db.vacia.find({|", "set", FILTER_TOP, "vacio"),
    # agregación
    (U + "aggregate([{|", "ordered", ["$match", "$group", "$project", "$sort", "$limit"], "tienda"),
    (U + "aggregate([{|", "absent", [*BAN, "name"], "tienda"),
    (U + "aggregate([{$m|", "top1", ["$match"], "tienda"),
    (U + "aggregate([{$o|", "absent", ["$out"], "tienda"),
    (U + "aggregate([{$me|", "absent", ["$merge"], "tienda"),
    (U + "aggregate([{$match: {|", "contains", ["name", "$and", "$or"], "tienda"),
    (U + "aggregate([{$match: {a: 1}}, {|", "contains", ["$group"], "tienda"),
    (U + "aggregate([{$match: {a: 1}}, {$group: {|", "set", ["_id"], "tienda"),
    (U + "aggregate([{$group: {_id: '$a', n: {|", "ordered", ["$sum", "$avg", "$min", "$max", "$first"], "tienda"),
    (U + "aggregate([{$group: {_id: '$a', n: {|", "absent", ["$accumulator", "$function", "_id", "name"], "tienda"),
    (U + "aggregate([{$group: {_id: {|", "contains", ["$year", "$dateToString"], "tienda"),
    (U + "aggregate([{$project: {|", "set", USERS, "tienda"),
    (U + "aggregate([{$project: {x: {|", "contains", ["$concat", "$cond"], "tienda"),
    (U + "aggregate([{$project: {x: {$cond: [{|", "contains", ["$gt"], "tienda"),
    (U + "aggregate([{$addFields: {|", "set", USERS, "tienda"),
    (U + "aggregate([{$sort: {|", "set", USERS, "tienda"),
    (U + "aggregate([{$set: {t: {|", "contains", ["$add"], "tienda"),
    (U + "aggregate([{$lookup: {|", "ordered", ["from", "localField", "foreignField", "as", "let", "pipeline"], "tienda"),
    (U + "aggregate([{$lookup: {from: 'orders', pipeline: [{|", "contains", ["$match"], "tienda"),
    (U + "aggregate([{$facet: {a: [{|", "contains", ["$match"], "tienda"),
    (U + "aggregate([{$facet: {|", "empty", [], "tienda"),
    (U + "aggregate([{$limit: |", "empty", [], "tienda"),
    (U + "aggregate([|", "empty", [], "tienda"),
    (U + "aggregate(|", "empty", [], "tienda"),
    (U + "aggregate([{$match: {a: 1}}], {|", "empty", [], "tienda"),
]  # fmt: skip


def build() -> tuple[dict, list[dict]]:
    cases = []
    for i, (text, mode, expect, cat) in enumerate(RAW, 1):
        cursor = text.index("|")
        cases.append(
            {
                "id": f"m{i:04d}",
                "group": "mongo",
                "mode": mode,
                "engine": "mongodb",
                "catalog": cat,
                "text": text[:cursor] + text[cursor + 1 :],
                "cursor": cursor,
                "expect": expect,
            }
        )
    return CATALOGS, cases


def render() -> dict[str, str]:
    cats, cases = build()
    return {
        "catalogs.toml": HEADER.format("Catálogos de metadatos del corpus de MongoDB.")
        + tomli_w.dumps({"catalog": cats}),
        "casos.toml": HEADER.format(
            "Casos de completion para MongoDB (modos top1, ordered, set, contains, absent, empty)."
        )
        + tomli_w.dumps({"case": cases}),
    }


def main() -> int:
    CORPUS.mkdir(exist_ok=True)
    for name, content in render().items():
        (CORPUS / name).write_text(content, encoding="utf-8")
    print(f"corpus mongo: {len(RAW)} casos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
