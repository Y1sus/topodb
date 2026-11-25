# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Intérprete estricto del subconjunto mongosh: texto a un Plan de pymongo, sin evaluar JavaScript.
from __future__ import annotations

import base64
import binascii
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from bson import Binary, Decimal128, Int64, MaxKey, MinKey, ObjectId, Timestamp
from bson.errors import InvalidId
from bson.regex import Regex

from tdb_driver.errors import StatementRejected

MAX_TEXT = 8_000_000
MAX_DEPTH = 64
INT64_MAX = 2**63 - 1
JS_KEYS = frozenset({"$where", "$function", "$accumulator"})
OUT_STAGES = frozenset({"$out", "$merge"})
_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_DB_FORBIDDEN = re.compile(r'[/\\. "$*<>:|?\x00]')
_REGEX_FLAGS = frozenset("imsxu")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}

READ_COMMANDS = frozenset(
    {
        "ping", "hello", "ismaster", "buildinfo", "listcollections", "listindexes",
        "listdatabases", "dbstats", "collstats", "count", "distinct", "find", "aggregate",
        "explain", "connectionstatus", "hostinfo", "serverstatus", "whatsmyuri", "datasize",
        "listcommands", "usersinfo", "rolesinfo", "top", "validate",
    }
)  # fmt: skip
WRITE_COMMANDS = frozenset(
    {
        "insert", "update", "delete", "findandmodify", "create", "drop", "dropdatabase",
        "createindexes", "dropindexes", "renamecollection", "collmod",
    }
)  # fmt: skip
FORBIDDEN_COMMANDS = frozenset({"eval", "mapreduce", "$eval"})


@dataclass(frozen=True, slots=True)
class Plan:
    """Operación ya validada: `op` nombra la ruta del driver y `args` lleva datos puros."""

    op: str
    database: str | None = None
    collection: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    write: bool = False


def reject(msg: str) -> StatementRejected:
    return StatementRejected(msg)


def check_db_name(name: str) -> str:
    if not name or len(name) > 63 or _DB_FORBIDDEN.search(name):
        raise ValueError(f"nombre de base inválido: {name!r}")
    return name


def check_collection_name(name: Any) -> str:
    if not isinstance(name, str) or not name or "\0" in name or name.startswith("$"):
        raise reject("nombre de colección inválido")
    return name


class _Parser:
    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0
        self.depth = 0

    def fail(self, msg: str) -> StatementRejected:
        return reject(f"{msg} (posición {self.i})")

    def ws(self) -> None:
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c.isspace():
                self.i += 1
            elif s.startswith("//", self.i):
                end = s.find("\n", self.i)
                self.i = n if end < 0 else end + 1
            elif s.startswith("/*", self.i):
                end = s.find("*/", self.i + 2)
                if end < 0:
                    raise self.fail("comentario sin cerrar")
                self.i = end + 2
            else:
                break

    def at_end(self) -> bool:
        return self.i >= len(self.s)

    def peek(self, n: int = 1) -> str:
        return self.s[self.i : self.i + n]

    def eat(self, token: str) -> bool:
        self.ws()
        if self.s.startswith(token, self.i):
            self.i += len(token)
            return True
        return False

    def expect(self, token: str) -> None:
        if not self.eat(token):
            raise self.fail(f"se esperaba {token!r}")

    def ident(self) -> str:
        self.ws()
        m = _IDENT.match(self.s, self.i)
        if m is None:
            raise self.fail("se esperaba un identificador")
        self.i = m.end()
        return m.group()

    def string(self) -> str:
        quote = self.s[self.i]
        self.i += 1
        out: list[str] = []
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c == quote:
                self.i += 1
                return "".join(out)
            if c == "\n":
                raise self.fail("cadena sin cerrar")
            if c == "\\":
                self.i += 1
                out.append(self._escape())
                continue
            out.append(c)
            self.i += 1
        raise self.fail("cadena sin cerrar")

    def _escape(self) -> str:
        s = self.s
        if self.i >= len(s):
            raise self.fail("escape incompleto")
        c = s[self.i]
        self.i += 1
        if c == "u":
            hexa = s[self.i : self.i + 4]
            if not re.fullmatch(r"[0-9a-fA-F]{4}", hexa):
                raise self.fail("escape \\u inválido")
            self.i += 4
            code = int(hexa, 16)
            if 0xD800 <= code < 0xDC00 and s.startswith("\\u", self.i):
                low = s[self.i + 2 : self.i + 6]
                if re.fullmatch(r"[dD][c-fC-F][0-9a-fA-F]{2}", low):
                    self.i += 6
                    return chr(0x10000 + ((code - 0xD800) << 10) + (int(low, 16) - 0xDC00))
            if 0xD800 <= code < 0xE000:
                raise self.fail("sustituto UTF-16 suelto")
            return chr(code)
        if c == "x":
            hexa = s[self.i : self.i + 2]
            if not re.fullmatch(r"[0-9a-fA-F]{2}", hexa):
                raise self.fail("escape \\x inválido")
            self.i += 2
            return chr(int(hexa, 16))
        if c.isdigit() and c != "0":
            raise self.fail("escape octal no soportado")
        if c == "\n":
            return ""
        return _ESCAPES.get(c, c)

    def regex(self) -> Regex:
        s, n = self.s, len(self.s)
        self.i += 1
        start = self.i
        in_class = False
        while self.i < n:
            c = s[self.i]
            if c == "\n":
                break
            if c == "\\":
                self.i += 2
                continue
            if c == "[":
                in_class = True
            elif c == "]":
                in_class = False
            elif c == "/" and not in_class:
                pattern = s[start : self.i]
                self.i += 1
                m = re.compile(r"[a-z]*").match(s, self.i)
                flags = m.group() if m else ""
                self.i += len(flags)
                if not pattern or set(flags) - _REGEX_FLAGS:
                    raise self.fail("expresión regular o banderas no soportadas")
                return Regex(pattern, "".join(sorted(set(flags))))
            self.i += 1
        raise self.fail("expresión regular sin cerrar")

    def number(self, sign: int) -> int | float:
        m = _NUMBER.match(self.s, self.i)
        if m is None:
            raise self.fail("número inválido")
        self.i = m.end()
        text = m.group()
        if re.fullmatch(r"\d+", text):
            value = int(text)
            return sign * value if value <= INT64_MAX else float(sign * value)
        return sign * float(text)

    def value(self) -> Any:
        self.ws()
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.fail("anidamiento excesivo")
        try:
            return self._value()
        finally:
            self.depth -= 1

    def _value(self) -> Any:
        if self.at_end():
            raise self.fail("valor incompleto")
        c = self.s[self.i]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.array()
        if c in "'\"":
            return self.string()
        if c == "/":
            return self.regex()
        if c == "-" or c == "+":
            self.i += 1
            self.ws()
            sign = -1 if c == "-" else 1
            if self.s.startswith("Infinity", self.i):
                self.i += len("Infinity")
                return sign * float("inf")
            return self.number(sign)
        if c.isdigit() or c == ".":
            return self.number(1)
        if c.isalpha() or c in "_$":
            return self.word()
        raise self.fail(f"carácter no soportado {c!r}")

    def obj(self) -> dict[str, Any]:
        self.i += 1
        out: dict[str, Any] = {}
        while True:
            self.ws()
            if self.eat("}"):
                return out
            if self.at_end():
                raise self.fail("objeto sin cerrar")
            c = self.s[self.i]
            if c in "'\"":
                key = self.string()
            elif c.isdigit():
                key = str(self.number(1))
            else:
                key = self.ident()
            self.expect(":")
            out[key] = self.value()
            self.ws()
            if self.eat(","):
                continue
            self.expect("}")
            return out

    def array(self) -> list[Any]:
        self.i += 1
        out: list[Any] = []
        while True:
            self.ws()
            if self.eat("]"):
                return out
            out.append(self.value())
            self.ws()
            if self.eat(","):
                continue
            self.expect("]")
            return out

    def args(self) -> list[Any]:
        self.expect("(")
        out: list[Any] = []
        while True:
            self.ws()
            if self.eat(")"):
                return out
            out.append(self.value())
            self.ws()
            if self.eat(","):
                continue
            self.expect(")")
            return out

    def word(self) -> Any:
        name = self.ident()
        consts = {
            "true": True,
            "false": False,
            "null": None,
            "undefined": None,
            "NaN": float("nan"),
            "Infinity": float("inf"),
        }
        if name in consts:
            return consts[name]
        is_new = name == "new"
        if is_new:
            name = self.ident()
        self.ws()
        if self.peek() != "(":
            raise self.fail(f"identificador no soportado: {name}")
        if name == "Date" and not is_new:
            raise self.fail("Date() sin new devuelve texto en JavaScript: usa new Date o ISODate")
        make = _CONSTRUCTORS.get(name)
        if make is None:
            raise self.fail(f"función o constructor no soportado: {name}")
        try:
            return make(self.args())
        except (TypeError, ValueError, InvalidId, binascii.Error, OverflowError, IndexError) as e:
            raise self.fail(f"argumentos inválidos para {name}: {type(e).__name__}") from None


def _object_id(a: list[Any]) -> ObjectId:
    return ObjectId(a[0]) if a else ObjectId()


def _date(a: list[Any]) -> datetime:
    if not a:
        return datetime.now(UTC)
    v = a[0]
    if isinstance(v, str):
        text = v.strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            text += "T00:00:00"
        d = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
        return d.replace(tzinfo=UTC) if d.tzinfo is None else d.astimezone(UTC)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=v)
    raise TypeError("fecha")


def _number_long(a: list[Any]) -> Int64:
    return Int64(int(a[0]))


def _decimal(a: list[Any]) -> Decimal128:
    return Decimal128(str(a[0]))


def _bindata(a: list[Any]) -> Binary:
    return Binary(base64.b64decode(a[1], validate=True), int(a[0]))


def _regexp(a: list[Any]) -> Regex:
    flags = a[1] if len(a) > 1 else ""
    if set(flags) - _REGEX_FLAGS:
        raise ValueError("banderas")
    return Regex(a[0], flags)


def _no_args(cls: Any) -> Any:
    def make(a: list[Any]) -> Any:
        if a:
            raise TypeError("sin argumentos")
        return cls()

    return make


_CONSTRUCTORS: dict[str, Any] = {
    "ObjectId": _object_id,
    "ISODate": _date,
    "Date": _date,
    "NumberLong": _number_long,
    "Long": _number_long,
    "NumberInt": lambda a: int(a[0]),
    "Int32": lambda a: int(a[0]),
    "Double": lambda a: float(a[0]),
    "NumberDecimal": _decimal,
    "Decimal128": _decimal,
    "UUID": lambda a: uuid.UUID(a[0]),
    "Timestamp": lambda a: Timestamp(int(a[0]), int(a[1])),
    "MinKey": _no_args(MinKey),
    "MaxKey": _no_args(MaxKey),
    "BinData": _bindata,
    "RegExp": _regexp,
}


def _scan(value: Any) -> None:
    """Rechaza JavaScript del lado del servidor en cualquier clave de cualquier documento."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k in JS_KEYS:
                raise reject(f"{k} ejecuta JavaScript en el servidor: no está permitido")
            _scan(v)
    elif isinstance(value, list):
        for v in value:
            _scan(v)


def _has_out_stage(value: Any) -> bool:
    if isinstance(value, dict):
        return any(k in OUT_STAGES or _has_out_stage(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_out_stage(v) for v in value)
    return False


def command_is_write(cmd: dict[str, Any]) -> bool:
    """Clasifica un comando crudo; lanza si no está en las listas (falla cerrado)."""
    if not cmd:
        raise reject("comando vacío")
    name = next(iter(cmd))
    low = name.lower()
    if low in FORBIDDEN_COMMANDS:
        raise reject(f"el comando {name} ejecuta JavaScript: no está permitido")
    if low == "explain":
        inner = cmd[name]
        if not isinstance(inner, dict):
            raise reject("explain requiere un documento de comando")
        return command_is_write(inner)
    if low == "aggregate":
        return _has_out_stage(cmd.get("pipeline"))
    if low in READ_COMMANDS:
        return False
    if low in WRITE_COMMANDS:
        return True
    raise reject(f"comando no permitido: {name}")


# ---- validadores de argumentos -------------------------------------------------------------


def _doc(v: Any, what: str, *, required: bool = False) -> dict[str, Any]:
    if v is None:
        if required:
            raise reject(f"{what} es obligatorio")
        return {}
    if not isinstance(v, dict):
        raise reject(f"{what} debe ser un documento")
    return v


def _docs(v: Any, what: str) -> list[dict[str, Any]]:
    if not isinstance(v, list) or not all(isinstance(x, dict) for x in v):
        raise reject(f"{what} debe ser una lista de documentos")
    return v


def _int(v: Any, what: str, *, low: int = 0) -> int:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, bool) or not isinstance(v, int) or v < low:
        raise reject(f"{what} debe ser un entero >= {low}")
    return int(v)


def _hint(v: Any) -> str | dict[str, Any]:
    if isinstance(v, str) or (isinstance(v, dict) and v):
        return v
    raise reject("hint debe ser un nombre de índice o un documento")


def _opts(v: Any, allowed: set[str], what: str) -> dict[str, Any]:
    d = _doc(v, what)
    extra = set(d) - allowed
    if extra:
        raise reject(f"opciones no soportadas en {what}: {', '.join(sorted(extra))}")
    out = dict(d)
    for k in ("limit", "skip", "maxTimeMS"):
        if k in out:
            out[k] = _int(out[k], k)
    if "hint" in out:
        out["hint"] = _hint(out["hint"])
    if "sort" in out:
        out["sort"] = _doc(out["sort"], "sort")
    if "collation" in out:
        out["collation"] = _doc(out["collation"], "collation")
    return out


def _arity(args: list[Any], low: int, high: int, name: str) -> list[Any]:
    if not low <= len(args) <= high:
        raise reject(f"{name} espera entre {low} y {high} argumentos (recibió {len(args)})")
    return args + [None] * (high - len(args))


def _update_doc(v: Any) -> dict[str, Any] | list[dict[str, Any]]:
    if isinstance(v, list):
        return _docs(v, "update")
    d = _doc(v, "update", required=True)
    if not d or not all(k.startswith("$") for k in d):
        raise reject("update debe usar operadores ($set, ...) o ser un pipeline; usa replaceOne")
    return d


def _replacement(v: Any) -> dict[str, Any]:
    d = _doc(v, "documento de reemplazo", required=True)
    if any(k.startswith("$") for k in d):
        raise reject("el documento de reemplazo no puede tener operadores; usa updateOne")
    return d


FIND_OPTS = {"allowDiskUse", "collation", "hint", "limit", "maxTimeMS", "skip", "sort"}
COUNT_OPTS = {"collation", "hint", "limit", "maxTimeMS", "skip"}
AGG_OPTS = {
    "allowDiskUse", "collation", "hint", "maxTimeMS", "let", "comment", "batchSize", "cursor",
    "explain",
}  # fmt: skip
UPDATE_OPTS = {"upsert", "arrayFilters", "hint", "collation", "let", "bypassDocumentValidation"}
FIND_AND_OPTS = {
    "projection", "sort", "upsert", "returnNewDocument", "returnDocument", "arrayFilters",
    "hint", "collation", "maxTimeMS", "let", "fields", "new", "remove", "update",
}  # fmt: skip
INDEX_OPTS = {
    "name", "unique", "sparse", "expireAfterSeconds", "partialFilterExpression", "collation",
    "hidden", "weights", "default_language", "language_override", "textIndexVersion",
    "2dsphereIndexVersion", "bits", "min", "max", "wildcardProjection", "background",
}  # fmt: skip
CREATE_COLL_OPTS = {
    "capped", "size", "max", "validator", "validationLevel", "validationAction", "collation",
    "timeseries", "expireAfterSeconds", "clusteredIndex", "viewOn", "pipeline",
}  # fmt: skip
VERBOSITY = {"queryPlanner", "executionStats", "allPlansExecution"}


def _verbosity(args: list[Any]) -> str:
    a = _arity(args, 0, 1, "explain")[0]
    if a is None:
        return "queryPlanner"
    if a is True:
        return "allPlansExecution"
    if a is False:
        return "queryPlanner"
    if isinstance(a, str) and a in VERBOSITY:
        return a
    raise reject("explain admite queryPlanner, executionStats o allPlansExecution")


def _agg_args(args: list[Any]) -> dict[str, Any]:
    pipeline, options = _arity(args, 1, 2, "aggregate")
    if not isinstance(pipeline, list) or not all(
        isinstance(s, dict) and len(s) == 1 for s in pipeline
    ):
        raise reject("aggregate requiere una lista de etapas de un solo operador cada una")
    opts = _opts(options, AGG_OPTS, "aggregate")
    explain = opts.pop("explain", None)
    for k in ("comment", "batchSize", "cursor"):
        opts.pop(k, None)
    return {"pipeline": pipeline, "options": opts, "explain": explain}


# ---- cursores encadenables ------------------------------------------------------------------

CURSOR_NOOP = {"toArray", "pretty"}
CURSOR_IGNORED = {"batchSize", "comment"}


def _find_plan(coll: str, db: str | None, method: str, args: list[Any], chain: list) -> Plan:
    filt, proj, options = (_arity(args, 0, 3 if method == "find" else 2, method) + [None])[:3]
    spec: dict[str, Any] = {"filter": _doc(filt, "filtro")}
    if proj is not None:
        spec["projection"] = _doc(proj, "proyección")
    if method == "find" and options is not None:
        spec.update(_opts(options, FIND_OPTS, "find"))
    if method == "findOne":
        spec["limit"] = 1
    explain: str | None = None
    count_kind: str | None = None
    for name, cargs in chain:
        if explain is not None or count_kind is not None:
            raise reject("no se puede encadenar después de explain/count")
        if method == "findOne":
            raise reject("findOne devuelve un documento: no admite cursor encadenado")
        if name in CURSOR_NOOP:
            _arity(cargs, 0, 0, name)
        elif name in CURSOR_IGNORED:
            _arity(cargs, 0, 1, name)
        elif name == "sort":
            spec["sort"] = _doc(_arity(cargs, 1, 1, name)[0], "sort", required=True)
        elif name in ("limit", "skip", "maxTimeMS"):
            spec[name] = _int(_arity(cargs, 1, 1, name)[0], name)
        elif name in ("projection", "project"):
            spec["projection"] = _doc(_arity(cargs, 1, 1, name)[0], "proyección", required=True)
        elif name == "hint":
            spec["hint"] = _hint(_arity(cargs, 1, 1, name)[0])
        elif name == "collation":
            spec["collation"] = _doc(_arity(cargs, 1, 1, name)[0], "collation", required=True)
        elif name == "allowDiskUse":
            a = _arity(cargs, 0, 1, name)[0]
            spec["allowDiskUse"] = True if a is None else bool(a)
        elif name == "explain":
            explain = _verbosity(cargs)
        elif name in ("count", "size", "itcount"):
            _arity(cargs, 0, 0, name)
            count_kind = name
        else:
            raise reject(f"método de cursor no soportado: {name}")
    if explain is not None:
        return _command_plan(db, {"explain": _find_command(coll, spec), "verbosity": explain})
    if count_kind is not None:
        opts = {k: spec[k] for k in ("hint", "maxTimeMS", "collation") if k in spec}
        if count_kind != "count":
            opts.update({k: spec[k] for k in ("limit", "skip") if k in spec})
        return Plan("count_documents", db, coll, {"filter": spec["filter"], "options": opts})
    return Plan("find", db, coll, spec)


def _find_command(coll: str, spec: dict[str, Any]) -> dict[str, Any]:
    cmd: dict[str, Any] = {"find": coll, "filter": spec["filter"]}
    for k in (
        "projection",
        "sort",
        "limit",
        "skip",
        "hint",
        "collation",
        "maxTimeMS",
        "allowDiskUse",
    ):
        if k in spec:
            cmd[k] = spec[k]
    return cmd


def _command_plan(db: str | None, cmd: dict[str, Any], *, admin: bool = False) -> Plan:
    return Plan(
        "command",
        "admin" if admin else db,
        None,
        {"cmd": cmd},
        write=command_is_write(cmd),
    )


def _aggregate_plan(coll: str | None, db: str | None, args: list[Any], chain: list) -> Plan:
    spec = _agg_args(args)
    explain: str | None = None
    for name, cargs in chain:
        if explain is not None:
            raise reject("no se puede encadenar después de explain")
        if name in CURSOR_NOOP:
            _arity(cargs, 0, 0, name)
        elif name == "explain":
            explain = _verbosity(cargs)
        else:
            raise reject(f"método de cursor no soportado en aggregate: {name}")
    if spec["explain"] is not None and explain is None:
        explain = "queryPlanner" if spec["explain"] is True else _verbosity([spec["explain"]])
    write = _has_out_stage(spec["pipeline"])
    if explain is not None:
        cmd: dict[str, Any] = {"aggregate": coll if coll is not None else 1}
        cmd.update(pipeline=spec["pipeline"], cursor={}, **spec["options"])
        return _command_plan(db, {"explain": cmd, "verbosity": explain})
    return Plan(
        "aggregate", db, coll, {"pipeline": spec["pipeline"], "options": spec["options"]}, write
    )


def _collection_plan(coll: str, db: str | None, method: str, args: list[Any], chain: list) -> Plan:
    if method in ("find", "findOne"):
        return _find_plan(coll, db, method, args, chain)
    if method == "aggregate":
        return _aggregate_plan(coll, db, args, chain)
    if chain:
        raise reject(f"{method} no admite métodos encadenados")
    if method in ("count", "countDocuments"):
        filt, options = _arity(args, 0, 2, method)
        opts = _opts(options, COUNT_OPTS, method)
        return Plan("count_documents", db, coll, {"filter": _doc(filt, "filtro"), "options": opts})
    if method == "estimatedDocumentCount":
        opts = _opts(_arity(args, 0, 1, method)[0], {"maxTimeMS"}, method)
        return Plan("estimated_count", db, coll, {"options": opts})
    if method == "distinct":
        field_, query, options = _arity(args, 1, 3, method)
        if not isinstance(field_, str) or not field_:
            raise reject("distinct requiere el nombre del campo")
        opts = _opts(options, {"collation", "maxTimeMS"}, method)
        return Plan(
            "distinct",
            db,
            coll,
            {"field": field_, "filter": _doc(query, "filtro"), "options": opts},
        )
    if method == "insertOne":
        doc, options = _arity(args, 1, 2, method)
        opts = _opts(options, {"bypassDocumentValidation"}, method)
        return Plan(
            "insert_one",
            db,
            coll,
            {"doc": _doc(doc, "documento", required=True), "options": opts},
            True,
        )
    if method == "insertMany":
        docs, options = _arity(args, 1, 2, method)
        opts = _opts(options, {"ordered", "bypassDocumentValidation"}, method)
        return Plan(
            "insert_many", db, coll, {"docs": _docs(docs, "documentos"), "options": opts}, True
        )
    if method in ("updateOne", "updateMany"):
        filt, upd, options = _arity(args, 2, 3, method)
        opts = _opts(options, UPDATE_OPTS, method)
        op = "update_one" if method == "updateOne" else "update_many"
        return Plan(
            op,
            db,
            coll,
            {
                "filter": _doc(filt, "filtro", required=True),
                "update": _update_doc(upd),
                "options": opts,
            },
            True,
        )
    if method == "replaceOne":
        filt, doc, options = _arity(args, 2, 3, method)
        opts = _opts(
            options, {"upsert", "hint", "collation", "let", "bypassDocumentValidation"}, method
        )
        return Plan(
            "replace_one",
            db,
            coll,
            {
                "filter": _doc(filt, "filtro", required=True),
                "doc": _replacement(doc),
                "options": opts,
            },
            True,
        )
    if method in ("deleteOne", "deleteMany"):
        filt, options = _arity(args, 1, 2, method)
        opts = _opts(options, {"collation", "hint", "let"}, method)
        op = "delete_one" if method == "deleteOne" else "delete_many"
        return Plan(
            op, db, coll, {"filter": _doc(filt, "filtro", required=True), "options": opts}, True
        )
    if method in ("findOneAndUpdate", "findOneAndReplace"):
        filt, body, options = _arity(args, 2, 3, method)
        replace = method == "findOneAndReplace"
        allowed = FIND_AND_OPTS - {"remove", "update", "new", "fields"}
        opts = _opts(options, allowed - {"arrayFilters"} if replace else allowed, method)
        return Plan(
            "find_one_and_replace" if replace else "find_one_and_update",
            db,
            coll,
            {
                "filter": _doc(filt, "filtro", required=True),
                "update": _replacement(body) if replace else _update_doc(body),
                "options": opts,
            },
            True,
        )
    if method == "findOneAndDelete":
        filt, options = _arity(args, 1, 2, method)
        opts = _opts(options, {"projection", "sort", "hint", "collation", "maxTimeMS"}, method)
        return Plan(
            "find_one_and_delete",
            db,
            coll,
            {"filter": _doc(filt, "filtro", required=True), "options": opts},
            True,
        )
    if method == "drop":
        _arity(args, 0, 1, method)
        return Plan("drop", db, coll, {}, True)
    if method == "createIndex":
        keys, options = _arity(args, 1, 2, method)
        opts = _opts(options, INDEX_OPTS, method)
        return Plan(
            "create_index",
            db,
            coll,
            {"keys": _doc(keys, "claves", required=True), "options": opts},
            True,
        )
    if method == "createIndexes":
        specs, options = _arity(args, 1, 2, method)
        opts = _opts(options, INDEX_OPTS, method)
        return Plan(
            "create_indexes", db, coll, {"specs": _docs(specs, "claves"), "options": opts}, True
        )
    if method == "dropIndex":
        target = _arity(args, 1, 1, method)[0]
        if not (isinstance(target, str) or (isinstance(target, dict) and target)):
            raise reject("dropIndex requiere un nombre o un documento de claves")
        return Plan("drop_index", db, coll, {"target": target}, True)
    if method == "dropIndexes":
        _arity(args, 0, 1, method)
        return Plan("drop_indexes", db, coll, {}, True)
    if method == "getIndexes":
        _arity(args, 0, 0, method)
        return Plan("list_indexes", db, coll, {})
    if method == "renameCollection":
        new, drop_target = _arity(args, 1, 2, method)
        return Plan(
            "rename",
            db,
            coll,
            {"to": check_collection_name(new), "dropTarget": bool(drop_target)},
            True,
        )
    if method == "stats":
        _arity(args, 0, 1, method)
        return _command_plan(db, {"collStats": coll})
    raise reject(f"método de colección no soportado: {method}")


def _db_plan(db: str | None, method: str, args: list[Any], chain: list) -> Plan:
    if method == "aggregate":
        return _aggregate_plan(None, db, args, chain)
    if chain:
        raise reject(f"{method} no admite métodos encadenados")
    if method in ("runCommand", "adminCommand"):
        cmd = _arity(args, 1, 2, method)[0]
        if isinstance(cmd, str) and cmd:
            cmd = {cmd: 1}
        return _command_plan(
            db, _doc(cmd, "comando", required=True), admin=method == "adminCommand"
        )
    if method == "getCollectionNames":
        _arity(args, 0, 1, method)
        return Plan("list_collection_names", db)
    if method == "getCollectionInfos":
        filt = _arity(args, 0, 2, method)[0]
        return Plan("list_collection_infos", db, None, {"filter": _doc(filt, "filtro")})
    if method == "getName":
        return Plan("db_name", db)
    if method == "stats":
        _arity(args, 0, 1, method)
        return _command_plan(db, {"dbStats": 1})
    if method == "version":
        return _command_plan(db, {"buildInfo": 1})
    if method == "hello":
        return _command_plan(db, {"hello": 1})
    if method == "dropDatabase":
        _arity(args, 0, 1, method)
        return Plan("drop_database", db, None, {}, True)
    if method == "createCollection":
        name, options = _arity(args, 1, 2, method)
        opts = _opts(options, CREATE_COLL_OPTS, method)
        return Plan("create_collection", db, check_collection_name(name), {"options": opts}, True)
    raise reject(f"método de base no soportado: {method}")


Step = tuple[str, Any]


def _steps(p: _Parser) -> list[Step]:
    p.ws()
    if p.ident() != "db":
        raise p.fail("la sentencia debe empezar con db")
    steps: list[Step] = []
    while True:
        p.ws()
        c = p.peek()
        if c == ".":
            p.i += 1
            steps.append(("attr", p.ident()))
        elif c == "[":
            p.i += 1
            p.ws()
            if p.at_end() or p.s[p.i] not in "'\"":
                raise p.fail("se esperaba el nombre de la colección entre comillas")
            name = p.string()
            p.expect("]")
            steps.append(("attr", name))
        elif c == "(":
            steps.append(("call", p.args()))
        else:
            return steps


def _interpret(steps: list[Step]) -> Plan:
    i, n = 0, len(steps)
    db: str | None = None
    coll: str | None = None

    def attrs() -> list[str]:
        nonlocal i
        out = []
        while i < n and steps[i][0] == "attr":
            out.append(steps[i][1])
            i += 1
        return out

    def call() -> list[Any]:
        nonlocal i
        if i >= n or steps[i][0] != "call":
            raise reject("falta la llamada al método: la sentencia no ejecuta nada")
        args = steps[i][1]
        i += 1
        return args

    while True:
        names = attrs()
        if not names:
            raise reject("se esperaba un nombre tras db")
        method = names[-1]
        prefix = names[:-1]
        if method == "getSiblingDB" and not prefix and coll is None:
            a = _arity(call(), 1, 1, method)[0]
            try:
                db = check_db_name(a if isinstance(a, str) else "")
            except ValueError as e:
                raise reject(str(e)) from None
            continue
        if method == "getCollection" and not prefix and coll is None:
            coll = check_collection_name(_arity(call(), 1, 1, method)[0])
            nxt = attrs()
            if not nxt:
                raise reject("falta el método tras getCollection")
            prefix, method = nxt[:-1], nxt[-1]
            coll = ".".join([coll, *prefix])
            break
        if not prefix:
            break
        coll = ".".join(prefix)
        break
    args = call()
    explain: str | None = None
    if coll is not None and method == "explain":
        explain = _verbosity(args)
        names = attrs()
        if len(names) != 1:
            raise reject("explain debe ir seguido de un método")
        method, args = names[0], call()
    chain: list[tuple[str, list[Any]]] = []
    while i < n:
        if steps[i][0] != "attr" or i + 1 >= n or steps[i + 1][0] != "call":
            raise reject("encadenado no soportado")
        chain.append((steps[i][1], steps[i + 1][1]))
        i += 2
    if coll is None:
        return _db_plan(db, method, args, chain)
    if explain is not None:
        return _explain_collection(coll, db, method, args, chain, explain)
    return _collection_plan(coll, db, method, args, chain)


def _explain_collection(
    coll: str, db: str | None, method: str, args: list[Any], chain: list, verbosity: str
) -> Plan:
    if method == "find":
        plan = _find_plan(coll, db, method, args, [*chain, ("explain", [verbosity])])
    elif method == "aggregate":
        plan = _aggregate_plan(coll, db, args, [*chain, ("explain", [verbosity])])
    elif method in ("count", "countDocuments"):
        filt = _arity(args, 0, 2, method)[0]
        plan = _command_plan(
            db, {"explain": {"count": coll, "query": _doc(filt, "filtro")}, "verbosity": verbosity}
        )
    elif method == "distinct":
        field_, query = _arity(args, 1, 3, method)[:2]
        if not isinstance(field_, str) or not field_:
            raise reject("distinct requiere el nombre del campo")
        inner = {"distinct": coll, "key": field_, "query": _doc(query, "filtro")}
        plan = _command_plan(db, {"explain": inner, "verbosity": verbosity})
    else:
        raise reject(f"explain no soporta {method}")
    return plan


def parse_script(text: str) -> Plan:
    """Texto mongosh de UNA sentencia a un Plan. Lanza StatementRejected si no lo entiende."""
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise reject("sentencia demasiado grande o inválida")
    p = _Parser(text)
    p.ws()
    if p.at_end():
        raise reject("sentencia vacía")
    m = _IDENT.match(text, p.i)
    word = m.group() if m else ""
    if word == "show":
        p.i = m.end()  # type: ignore[union-attr]
        what = p.ident()
        plan = _show(what)
    elif word == "use":
        p.i = m.end()  # type: ignore[union-attr]
        p.ws()
        name = re.compile(r"[^\s;]+").match(text, p.i)
        if name is None:
            raise p.fail("use requiere el nombre de la base")
        p.i = name.end()
        try:
            plan = Plan("use", check_db_name(name.group()))
        except ValueError as e:
            raise reject(str(e)) from None
    elif word == "db":
        steps = _steps(p)
        plan = _interpret(steps)
        _scan_plan(plan)
    else:
        raise reject(
            "solo se admite db.<colección>.<método>(...), show dbs|collections y use <base>"
        )
    p.ws()
    p.eat(";")
    p.ws()
    if not p.at_end():
        raise reject("solo se permite una sentencia por ejecución")
    return plan


def _show(what: str) -> Plan:
    if what in ("dbs", "databases"):
        return Plan("show_dbs")
    if what in ("collections", "tables"):
        return Plan("show_collections")
    raise reject(f"show {what} no está soportado")


def _scan_plan(plan: Plan) -> None:
    _scan(plan.args)
