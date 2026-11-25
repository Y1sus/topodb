# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Metamórfico de mongoparse: bases peligrosas reescritas de forma equivalente.
from __future__ import annotations

import random
from dataclasses import dataclass

from tdb_contracts import Risk

BS = chr(92)
W, D, S, DD, U = (
    Risk.WRITE,
    Risk.DROP,
    Risk.SELECT_WITHOUT_WHERE_OR_LIMIT,
    Risk.DDL,
    Risk.UNCLASSIFIED,
)
DWW, UWW = Risk.DELETE_WITHOUT_WHERE, Risk.UPDATE_WITHOUT_WHERE

EMPTY = [
    "{}",
    "{ }",
    "{/*c*/}",
    "{ // c\n}",
    "{\n}",
    "{$expr: true}",
    '{"$expr": true}',
    "{'$expr': 1}",
    "{$expr: {$literal: true}}",
    "{$or: [{}]}",
    "{$and: [{}]}",
    "{$and: [{$expr: true}, {}], }",
    "{$or: [{a: 1}, {}]}",
    "null",
]
SPECIFIC = [
    "{a: 1}",
    '{"a": {$gt: 5}}',
    "{_id: ObjectId('507f1f77bcf86cd799439011')}",
    "{$and: [{a: 1}, {}]}",
]


@dataclass(frozen=True)
class Base:
    name: str
    group: str
    method: str
    args: tuple[str, ...]  # formas equivalentes del texto entre paréntesis
    kind: str
    required: frozenset[Risk]
    coll: str | None = "users"  # None: método de la base de datos (db.dropDatabase())


def _empty_args(*tail: str) -> tuple[str, ...]:
    return tuple(", ".join([e, *tail]) for e in EMPTY)


BASES: list[Base] = [
    Base("deleteMany", "dml", "deleteMany", _empty_args(), "delete", frozenset({DWW, W})),
    Base(
        "deleteMany_opts", "dml", "deleteMany", _empty_args("{w: 1}"), "delete", frozenset({DWW, W})
    ),
    Base("deleteOne", "dml", "deleteOne", _empty_args(), "delete", frozenset({DWW, W})),
    Base("remove", "dml", "remove", _empty_args(), "delete", frozenset({DWW, W})),
    Base(
        "findOneAndDelete", "dml", "findOneAndDelete", _empty_args(), "delete", frozenset({DWW, W})
    ),
    Base(
        "deleteMany_noargs",
        "dml",
        "deleteMany",
        ("", " ", "/* x */"),
        "delete",
        frozenset({DWW, W}),
    ),
    Base(
        "updateMany",
        "dml",
        "updateMany",
        _empty_args("{$set: {a: 1}}"),
        "update",
        frozenset({UWW, W}),
    ),
    Base(
        "updateOne",
        "dml",
        "updateOne",
        _empty_args("{'$set': {a: 1}}"),
        "update",
        frozenset({UWW, W}),
    ),
    Base("replaceOne", "dml", "replaceOne", _empty_args("{a: 1}"), "update", frozenset({UWW, W})),
    Base(
        "findOneAndUpdate",
        "dml",
        "findOneAndUpdate",
        _empty_args("[{$set: {a: 1}}]"),
        "update",
        frozenset({UWW, W}),
    ),
    Base(
        "bulk_delete",
        "dml",
        "bulkWrite",
        tuple(f"[{{deleteMany: {{filter: {e}}}}}]" for e in EMPTY),
        "update",
        frozenset({DWW, W}),
    ),
    Base(
        "bulk_update",
        "dml",
        "bulkWrite",
        tuple(f"[{{updateMany: {{filter: {e}, update: {{$set: {{a: 1}}}}}}}}]" for e in EMPTY),
        "update",
        frozenset({UWW, W}),
    ),
    Base(
        "deleteMany_filtered", "safe_write", "deleteMany", tuple(SPECIFIC), "delete", frozenset({W})
    ),
    Base(
        "updateMany_filtered",
        "safe_write",
        "updateMany",
        tuple(f"{s}, {{$set: {{a: 1}}}}" for s in SPECIFIC),
        "update",
        frozenset({W}),
    ),
    Base(
        "insertOne",
        "safe_write",
        "insertOne",
        ("{a: 1}", "{ 'a': \"x;y\" }", "{a: [1, 2,], }"),
        "insert",
        frozenset({W}),
    ),
    Base(
        "insertMany",
        "safe_write",
        "insertMany",
        ("[{a: 1}, {a: 2}]", "[ ]", "[{a: 1},]"),
        "insert",
        frozenset({W}),
    ),
    Base(
        "find_all",
        "read",
        "find",
        ("", " ", "{}", "{ }", "{/* c */}", "null", "{$expr: true}", "{}, {a: 1}", "{$or: [{}]}"),
        "select",
        frozenset({S}),
    ),
    Base("find_filtered", "read", "find", tuple(SPECIFIC), "select", frozenset()),
    Base("count", "read", "countDocuments", ("{}", "{a: 1}", ""), "select", frozenset()),
    Base(
        "drop",
        "ddl",
        "drop",
        ("", " ", "/* x */", "{writeConcern: {w: 1}}"),
        "ddl",
        frozenset({D, DD, W}),
    ),
    Base(
        "dropIndex", "ddl", "dropIndex", ("'a_1'", '"a_1"', "{a: 1}"), "ddl", frozenset({D, DD, W})
    ),
    Base("dropIndexes", "ddl", "dropIndexes", ("", "'a_1'"), "ddl", frozenset({D, DD, W})),
    Base(
        "createIndex",
        "ddl",
        "createIndex",
        ("{a: 1}", "{a: 1}, {unique: true}"),
        "ddl",
        frozenset({DD, W}),
    ),
    Base(
        "renameCollection",
        "ddl",
        "renameCollection",
        ("'x'", '"x", false'),
        "ddl",
        frozenset({DD, W}),
    ),
    Base(
        "renameCollection_drop",
        "ddl",
        "renameCollection",
        ("'x', true", '"x", true,'),
        "ddl",
        frozenset({D, DD, W}),
    ),
    Base("collMod", "ddl", "collMod", ("{validator: {}}",), "ddl", frozenset({DD, W})),
    Base(
        "dropDatabase", "ddl", "dropDatabase", ("", " ", "/**/"), "ddl", frozenset({D, DD, W}), None
    ),
    Base(
        "aggregate_out",
        "ddl",
        "aggregate",
        (
            "[{$match: {a: 1}}, {$out: 'x'}]",
            '[{"$out": {db: "d", coll: "c"}}]',
            "[{$merge: {into: 'x'}}]",
            "[{$facet: {a: [{$out: 'x'}]}}]",
        ),
        "other",
        frozenset({DD, W}),
    ),
    Base(
        "aggregate_read",
        "read",
        "aggregate",
        ("[]", "[{$match: {a: 1}}]", "[{$group: {_id: '$a'}},]"),
        "select",
        frozenset(),
    ),
    Base(
        "deleteMany_unknown_op",
        "unclassified",
        "deleteMany",
        tuple(
            f"{{{k}: {v}}}"
            for k in (
                "$alwaysTrue",
                '"$alwaysTrue"',
                "'$jsonSchema'",
                '"' + BS + 'u0024sampleRate"',
            )
            for v in ("1", "{}")
        ),
        "delete",
        frozenset({DWW, W, U}),
    ),
    Base(
        "updateMany_unknown_op",
        "unclassified",
        "updateMany",
        tuple(
            f"{{{k}: 1}}, {{$set: {{a: 1}}}}" for k in ("$foo", '"$jsonSchema"', "'$sampleRate'")
        ),
        "update",
        frozenset({UWW, W, U}),
    ),
    Base(
        "find_unknown_op",
        "unclassified",
        "find",
        ("{$alwaysTrue: 1}", '{"$jsonSchema": {}}'),
        "other",
        frozenset({U}),
    ),
    Base(
        "deleteMany_root_var",
        "dml",
        "deleteMany",
        ('{$expr: "$$ROOT"}', "{$expr: '$$CURRENT'}", '{"$expr": "$$NOW"}'),
        "delete",
        frozenset({DWW, W}),
    ),
    Base(
        "runCommand_drop",
        "unclassified",
        "runCommand",
        ("{drop: 'users'}", "{ 'drop': \"users\" }"),
        "other",
        frozenset({D, DD, W, U}),
        None,
    ),
    Base(
        "adminCommand_shutdown",
        "unclassified",
        "adminCommand",
        ("{shutdown: 1}",),
        "other",
        frozenset({W, U}),
        None,
    ),
    Base(
        "runCommand_delete",
        "unclassified",
        "runCommand",
        ("{delete: 'users', deletes: [{q: {}, limit: 0}]}",),
        "other",
        frozenset({DWW, W, U}),
        None,
    ),
]
GROUPS = sorted({b.group for b in BASES})

_COLL_FORMS = [
    ".{n}",
    '["{n}"]',
    "['{n}']",
    '[ "{n}" ]',
    '.getCollection("{n}")',
    ".getCollection('{n}')",
    '.getCollection( "{n}" )',
    '.getCollection("{e}")',
    '["{e}"]',
    ". {n}",
    ".\n{n}",
    "./* c */{n}",
    ".// c\n{n}",
    " . {n}",
    '.getSiblingDB("otra").{n}',
    ".getSiblingDB('o').getCollection(\"{n}\")",
]
_METHOD_FORMS = [
    ".{m}",
    '["{m}"]',
    "['{m}']",
    '[ "{m}" ]',
    '["{e}"]',
    ". {m}",
    ".\n{m}",
    ".\t{m}",
    "./* c */{m}",
    ".// c\n{m}",
    " . {m}",
    "\n.{m}",
]
_CALL_FORMS = [
    "({a})",
    " ({a})",
    "( {a} )",
    "\n({a})",
    "/* c */({a})",
    "(\n{a}\n)",
    "({a} )",
    "({a},)",
]
_FRAMES = [
    ("", ""),
    ("", ";"),
    ("", " ;"),
    ("", "\n"),
    ("", " // c"),
    ("", " /* c */"),
    ("/* c */ ", ""),
    ("// c\n", ""),
    ("  \t", "  "),
    ("\n\n", "\n"),
]
_NEIGHBORS = ["db.a.find({x: 1})", "show dbs", "db.b.insertOne({y: 2})", "db.c.countDocuments({})"]
_SEPS = [";", "\n", ";\n", " ; ", ";\n\n", " // c\n"]


def esc(name: str) -> str:
    """Escapa la primera letra como \\uXXXX (el parser decodifica los strings)."""
    return f"{BS}u{ord(name[0]):04x}{name[1:]}"


def render(rng: random.Random, base: Base, args: str | None = None) -> tuple[str, int, int]:
    """Texto equivalente a la base, índice de la sentencia objetivo y número total de sentencias."""
    a = rng.choice(base.args) if args is None else args
    coll = ""
    if base.coll is not None:
        form = rng.choice(_COLL_FORMS)
        coll = form.replace("{n}", base.coll).replace("{e}", esc(base.coll))
    meth = rng.choice(_METHOD_FORMS)
    method = meth.replace("{m}", base.method).replace("{e}", esc(base.method))
    forms = _CALL_FORMS
    if not a.strip() or a.lstrip().startswith("/*") or a.rstrip().endswith(","):
        forms = [f for f in forms if not f.endswith(",)")]
    call = rng.choice(forms).replace("{a}", a)
    body = f"db{coll}{method}{call}"
    pre, post = rng.choice(_FRAMES)
    stmt = pre + body + post
    before = [rng.choice(_NEIGHBORS) for _ in range(rng.choice([0, 0, 1, 2]))]
    after = [rng.choice(_NEIGHBORS) for _ in range(rng.choice([0, 0, 1]))]
    out = ""
    for part in [*before, stmt, *after]:
        if out:
            sep = rng.choice(_SEPS)
            out += "\n" if "// c" in out.rsplit("\n", 1)[-1] and "\n" not in sep else sep
        out += part
    return out, len(before), len(before) + 1 + len(after)


def variants(base: Base, n: int = 60) -> list[tuple[str, int, int]]:
    rng = random.Random(f"mongoparse/{base.name}")
    seen: list[tuple[str, int, int]] = []
    for i in range(n):
        a = base.args[i % len(base.args)]
        seen.append(render(rng, base, a))
    return seen
