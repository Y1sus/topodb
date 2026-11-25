# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Generación aleatoria (semilla fija) con etiqueta por construcción y mutaciones para fuzz.
from __future__ import annotations

import random
import re
from dataclasses import dataclass

from mongo_variants import BS, EMPTY, SPECIFIC, esc

_COLLS = ["users", "orders", "a-b", "x_1", "logs2024", "ünïcode", "a.b"]
_STRINGS = [
    "plain",
    "a;b",
    "db.x.drop()",
    "// no",
    "/* no */",
    f"q{BS}'uote",
    f'd{BS}"quote',
    f"back{BS}{BS}slash",
    f"tab{BS}tnl{BS}n",
    f"{BS}x41{BS}x42",
    "{ ; } ( ) [ ]",
    "$where",
    "deleteMany({})",
]
_FIELDS = ["a", "name", "_id", "n.m", "$set"]
_FILTER_FIELDS = ["a", "name", "_id", "n.m"]
_HELPERS = [
    'ObjectId("507f1f77bcf86cd799439011")',
    'ISODate("2024-01-01T00:00:00Z")',
    "NumberLong(7)",
    "new Date('2024-05-06')",
    "/^ab+c/i",
]


def _string(rng: random.Random) -> str:
    q = rng.choice(["'", '"'])
    return q + rng.choice(_STRINGS) + q


def value(rng: random.Random, depth: int = 0) -> str:
    r = rng.random()
    if depth >= 3 or r < 0.35:
        return rng.choice(
            [
                str(rng.randint(-5, 999)),
                "true",
                "false",
                "null",
                "1.5e3",
                rng.choice(_HELPERS),
                _string(rng),
            ]
        )
    if r < 0.65:
        items = [f"{_key(rng)}: {value(rng, depth + 1)}" for _ in range(rng.randint(0, 3))]
        return "{" + ", ".join(items) + rng.choice(["", ","] if items else [""]) + "}"
    items = [value(rng, depth + 1) for _ in range(rng.randint(0, 3))]
    return "[" + ", ".join(items) + rng.choice(["", ","] if items else [""]) + "]"


def _key(rng: random.Random, fields: list[str] = _FIELDS) -> str:
    k = rng.choice(fields)
    return (
        rng.choice([k, f'"{k}"', f"'{k}'"]) if k.isidentifier() or k.startswith("$") else f'"{k}"'
    )


def _ws(rng: random.Random) -> str:
    return rng.choice(["", "", " ", "  ", "\n", "\t", " /* c */ ", " // c\n"])


def _spread(rng: random.Random, text: str) -> str:
    """Inserta blancos y comentarios tras coma o dos puntos, fuera de strings."""
    out, quote, i = [], "", 0
    while i < len(text):
        c = text[i]
        if quote:
            out.append(c)
            if c == BS and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
            out.append(c)
        elif c in ",:" and rng.random() < 0.5:
            out.append(c + _ws(rng))
        else:
            out.append(c)
        i += 1
    return "".join(out)


@dataclass(frozen=True)
class Gen:
    text: str
    kind: str
    risks: frozenset[str]


def _filter(rng: random.Random) -> tuple[str, bool]:
    """(texto del filtro, es vacío o siempre verdadero)."""
    r = rng.random()
    if r < 0.4:
        return rng.choice(EMPTY), True
    if r < 0.75:
        return rng.choice(SPECIFIC), False
    f = f"{{{_key(rng, _FILTER_FIELDS)}: {value(rng, 2)}}}"
    return f, False


def _access(rng: random.Random, coll: str, method: str) -> str:
    cform = rng.choice(
        [".{n}", '["{n}"]', "['{n}']", '.getCollection("{n}")', ".getCollection('{n}')", '["{e}"]']
    )
    if not coll.replace("_", "a").isalnum() or coll[0].isdigit():
        cform = rng.choice(['["{n}"]', "['{n}']", '.getCollection("{n}")'])
    mform = rng.choice([".{m}", '["{m}"]', "['{m}']", ". {m}", "./* c */{m}", '["{e}"]'])
    cform = cform.replace("{n}", coll).replace("{e}", esc(coll) if coll.isascii() else coll)
    mform = mform.replace("{m}", method).replace("{e}", esc(method))
    db = rng.choice(["db", "db", "db", 'db.getSiblingDB("otra")'])
    return f"{db}{cform}{mform}"


def statement(rng: random.Random) -> Gen:
    coll = rng.choice(_COLLS)
    r = rng.random()
    flt, empty = _filter(rng)
    upd = rng.choice(["{$set: {a: 1}}", "{$inc: {n: 1}}", "[{$set: {a: '$b'}}]"])
    doc = "{" + ", ".join(f"{_key(rng)}: {value(rng, 1)}" for _ in range(rng.randint(0, 3))) + "}"
    if r < 0.18:
        limit, limited = rng.choice(
            [
                ("", False),
                (".limit(10)", True),
                (".limit(0)", False),
                (".sort({a: 1}).limit(5).skip(1)", True),
                (".sort({a: -1})", False),
                (".skip(3)", False),
                (".limit(1).limit(0)", False),
                (".limit(0).limit(2)", True),
            ]
        )
        args = flt if rng.random() < 0.8 else ""
        tail = rng.choice(["", "", ".toArray()", ".pretty()", ".count()"])
        wide = (empty or not args) and not limited
        risks = frozenset({"select_without_where_or_limit"}) if wide else frozenset()
        return Gen(f"{_access(rng, coll, 'find')}({args}){limit}{tail}", "select", risks)
    if r < 0.28:
        m = rng.choice(
            ["findOne", "countDocuments", "count", "getIndexes", "estimatedDocumentCount"]
        )
        a = flt if m in ("findOne", "countDocuments", "count") else ""
        return Gen(f"{_access(rng, coll, m)}({a})", "select", frozenset())
    if r < 0.36:
        pipe = rng.choice(
            [
                "[]",
                "[{$match: " + flt + "}]",
                "[{$group: {_id: '$a', n: {$sum: 1}}}, {$sort: {n: -1}}]",
            ]
        )
        return Gen(f"{_access(rng, coll, 'aggregate')}({pipe})", "select", frozenset())
    if r < 0.40:
        tgt = rng.choice(["{$out: 'copia'}", "{$merge: {into: 'copia'}}"])
        return Gen(
            f"{_access(rng, coll, 'aggregate')}([{{$match: {flt}}}, {tgt}])",
            "other",
            frozenset({"ddl", "write"}),
        )
    if r < 0.48:
        many = rng.random() < 0.5
        a = f"[{doc}, {doc}]" if many else doc
        return Gen(
            f"{_access(rng, coll, 'insertMany' if many else 'insertOne')}({a})",
            "insert",
            frozenset({"write"}),
        )
    if r < 0.62:
        m = rng.choice(["updateOne", "updateMany", "findOneAndUpdate"])
        risks = {"write"} | ({"update_without_where"} if empty else set())
        return Gen(f"{_access(rng, coll, m)}({flt}, {upd})", "update", frozenset(risks))
    if r < 0.66:
        m = rng.choice(["replaceOne", "findOneAndReplace"])
        risks = {"write"} | ({"update_without_where"} if empty else set())
        return Gen(f"{_access(rng, coll, m)}({flt}, {doc})", "update", frozenset(risks))
    if r < 0.82:
        m = rng.choice(["deleteOne", "deleteMany", "findOneAndDelete", "remove"])
        risks = {"write"} | ({"delete_without_where"} if empty else set())
        a = flt if rng.random() < 0.9 else ""
        if not a:
            risks.add("delete_without_where")
        return Gen(f"{_access(rng, coll, m)}({a})", "delete", frozenset(risks))
    if r < 0.88:
        m = rng.choice(["drop", "dropIndexes"])
        return Gen(f"{_access(rng, coll, m)}()", "ddl", frozenset({"drop", "ddl", "write"}))
    if r < 0.93:
        m = rng.choice(["createIndex", "collMod", "createIndexes"])
        a = {"createIndex": "{a: 1}", "collMod": "{}", "createIndexes": "[{a: 1}]"}[m]
        return Gen(f"{_access(rng, coll, m)}({a})", "ddl", frozenset({"ddl", "write"}))
    if r < 0.96:
        return Gen(
            rng.choice(["show dbs", "show collections", "show  databases", "show\ttables"]),
            "select",
            frozenset(),
        )
    cmd = rng.choice(
        ["{ping: 1}", "{listCollections: 1}", "{dbStats: 1}", "'ping'", "{listDatabases: 1}"]
    )
    return Gen(f"db.{rng.choice(['runCommand', 'adminCommand'])}({cmd})", "select", frozenset())


def script(rng: random.Random) -> tuple[str, list[Gen]]:
    gens = [statement(rng) for _ in range(rng.randint(1, 4))]
    out = ""
    for i, g in enumerate(gens):
        text = _spread(rng, g.text) if rng.random() < 0.5 else g.text
        if i:
            sep = rng.choice([";", "\n", ";\n", " ; ", ";\n\n"])
            out += "\n" if "// c" in out.rsplit("\n", 1)[-1] and "\n" not in sep else sep
        out += rng.choice(["", "", " ", "/* c */ ", "// c\n"]) + text
    return out + rng.choice(["", ";", "\n", " // fin"]), gens


_ALPHABET = list("{}[]()'\"`;,.:/*\\\n $-_a1") + [
    "//",
    "/*",
    "*/",
    "db.",
    "drop()",
    "deleteMany",
    "\\u0064",
    "=>",
    "function",
    "\x00",
    "é",
    " ",
]


def mutate(rng: random.Random, text: str) -> str:
    """1 a 3 mutaciones destructivas: borrar, insertar, duplicar, intercambiar, truncar."""
    for _ in range(rng.randint(1, 3)):
        if not text:
            text = rng.choice(_ALPHABET)
            continue
        i = rng.randrange(len(text))
        op = rng.randrange(7)
        if op == 0:
            text = text[:i] + text[i + 1 :]
        elif op == 1:
            text = text[:i] + rng.choice(_ALPHABET) + text[i:]
        elif op == 2:
            j = min(len(text), i + rng.randint(1, 12))
            text = text[:j] + text[i:j] + text[j:]
        elif op == 3 and i + 1 < len(text):
            text = text[:i] + text[i + 1] + text[i] + text[i + 2 :]
        elif op == 4:
            text = text[:i]
        elif op == 5:
            text = text[:i] + rng.choice(_ALPHABET) + text[i + 1 :]
        else:
            text = text[:i] + text[min(len(text), i + rng.randint(2, 9)) :]
    return text


_BLANK = re.compile(r"//[^\n\r]*|/\*.*?(?:\*/|$)|'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"", re.S)
_BRACKET = re.compile(r"\[\s*([\"'])([A-Za-z]+)\1\s*\]")
_DEL = r"(?:deleteMany|deleteOne|findOneAndDelete|remove)"
_UPD = r"(?:updateOne|updateMany|replaceOne|findOneAndUpdate|findOneAndReplace|bulkWrite)"
_RULES: list[tuple[re.Pattern[str], frozenset[str]]] = [
    (re.compile(rf"\b{_DEL}\s*\("), frozenset({"write"})),
    (re.compile(rf"\b{_UPD}\s*\("), frozenset({"write"})),
    (re.compile(r"\b(?:insertOne|insertMany)\s*\("), frozenset({"write"})),
    (
        re.compile(r"\b(?:drop|dropDatabase|dropIndex|dropIndexes)\s*\("),
        frozenset({"drop", "ddl", "write"}),
    ),
    (
        re.compile(
            r"\b(?:createCollection|createIndex|createIndexes|renameCollection|collMod|convertToCapped|createView)\s*\("
        ),
        frozenset({"ddl", "write"}),
    ),
    (re.compile(rf"\b{_DEL}\s*\(\s*(?:\{{\s*\}})?\s*[,)]"), frozenset({"delete_without_where"})),
    (
        re.compile(r"\b(?:updateMany|updateOne)\s*\(\s*\{\s*\}\s*,"),
        frozenset({"update_without_where"}),
    ),
    (
        re.compile(r"\bfind\s*\(\s*(?:\{\s*\})?\s*\)\s*$"),
        frozenset({"select_without_where_or_limit"}),
    ),
]
_KEYS = re.compile(r"""[\"']?\$(?:out|merge)[\"']?\s*:""")


def required_risks(stmt_text: str) -> frozenset[str]:
    """Riesgos que exige un oráculo independiente (regex sobre código sin strings)."""
    plain = _BRACKET.sub(lambda m: "." + m.group(2), stmt_text)
    code = _BLANK.sub(lambda m: '""' if m.group()[0] in "'\"" else " ", plain)
    need: set[str] = set()
    for rx, risks in _RULES:
        if rx.search(code):
            need |= risks
    if _KEYS.search(_BLANK.sub(lambda m: " " if m.group().startswith("/") else m.group(), plain)):
        need |= {"ddl", "write"}
    return frozenset(need)
