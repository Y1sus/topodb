# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Vocabulario de MongoDB: métodos y operadores que aceptan a la vez el driver y mongoparse.
from __future__ import annotations

# Métodos de colección (db.<col>.<método>): intersección driver/mongoparse, por popularidad.
COLL_METHODS = (
    "find", "findOne", "aggregate", "countDocuments", "distinct", "insertOne", "insertMany",
    "updateOne", "updateMany", "deleteOne", "deleteMany", "replaceOne", "findOneAndUpdate",
    "findOneAndReplace", "findOneAndDelete", "count", "estimatedDocumentCount", "createIndex",
    "createIndexes", "getIndexes", "dropIndex", "dropIndexes", "renameCollection", "stats",
    "explain", "drop",
)  # fmt: skip

# Métodos de base (db.<método>) además de las colecciones.
DB_METHODS = (
    "getCollection", "getSiblingDB", "runCommand", "adminCommand", "getCollectionNames",
    "getCollectionInfos", "stats", "createCollection", "dropDatabase",
)  # fmt: skip

# Tras db.<col>.explain(): solo estos métodos.
EXPLAIN_TARGETS = ("find", "aggregate", "count", "distinct")

SHOW_TARGETS = ("dbs", "collections", "databases", "tables")
START = ("db", "show")

CURSOR_FIND = (
    "sort", "limit", "skip", "projection", "project", "hint", "collation", "maxTimeMS",
    "batchSize", "comment", "allowDiskUse", "pretty", "toArray", "explain", "count", "size",
    "itcount",
)  # fmt: skip
CURSOR_AGGREGATE = ("toArray", "pretty", "explain")
CURSOR_TERMINALS = frozenset({"toArray", "explain", "count", "size", "itcount"})
CURSOR_EXPLAIN_BANNED = frozenset({"explain", "count", "size", "itcount"})

# Claves de primer nivel de un filtro que mongoparse no marca como desconocidas.
FILTER_TOP = ("$and", "$or", "$nor", "$expr", "$text", "$comment")

FIELD_OPS = (
    "$eq", "$gt", "$gte", "$lt", "$lte", "$ne", "$in", "$nin", "$exists", "$regex", "$options",
    "$not", "$type", "$size", "$all", "$elemMatch", "$mod", "$bitsAllSet", "$bitsAnySet",
    "$bitsAllClear", "$bitsAnyClear",
)  # fmt: skip
ELEM_OPS = (*FIELD_OPS, "$and", "$or", "$nor")

UPDATE_OPS = (
    "$set", "$unset", "$inc", "$push", "$pull", "$addToSet", "$pop", "$mul", "$min", "$max",
    "$rename", "$currentDate", "$setOnInsert", "$pullAll", "$bit",
)  # fmt: skip

# Etapas de agregación. `$out` y `$merge` escriben: no se sugieren a propósito.
STAGES = (
    "$match", "$group", "$project", "$sort", "$limit", "$skip", "$lookup", "$unwind",
    "$addFields", "$set", "$unset", "$count", "$facet", "$sample", "$sortByCount",
    "$replaceRoot", "$replaceWith", "$bucket", "$bucketAuto", "$unionWith", "$graphLookup",
)  # fmt: skip

LOOKUP_KEYS = ("from", "localField", "foreignField", "as", "let", "pipeline")

ACCUMULATORS = (
    "$sum", "$avg", "$min", "$max", "$first", "$last", "$push", "$addToSet", "$count",
    "$stdDevPop", "$stdDevSamp", "$firstN", "$lastN", "$maxN", "$minN", "$mergeObjects",
)  # fmt: skip

EXPR_OPS = (
    "$eq", "$ne", "$gt", "$gte", "$lt", "$lte", "$and", "$or", "$not", "$cond", "$ifNull",
    "$sum", "$avg", "$min", "$max", "$first", "$last", "$push", "$addToSet", "$add",
    "$subtract", "$multiply", "$divide", "$mod", "$concat", "$substr", "$toLower", "$toUpper",
    "$trim", "$split", "$switch", "$in", "$size", "$arrayElemAt", "$filter", "$map", "$reduce",
    "$concatArrays", "$dateToString", "$year", "$month", "$dayOfMonth", "$toString", "$toInt",
    "$toDouble", "$toDate", "$toObjectId", "$ceil", "$floor", "$round", "$abs", "$cmp",
    "$literal", "$type", "$isNumber", "$mergeObjects", "$objectToArray", "$arrayToObject",
    "$strLenCP", "$let",
)  # fmt: skip

# Palabras que el intérprete estricto rechaza como clave en cualquier parte (JS en el servidor).
NEVER = frozenset({"$where", "$function", "$accumulator"})
# Etapas que escriben: nunca se sugieren.
WRITE_STAGES = frozenset({"$out", "$merge"})
