# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Resuelve cadenas SET/PREPARE/EXECUTE cerradas del plan y calcula sus dependencias de ejecución.
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from tdb_contracts import Engine, Risk, Statement, StatementKind

from tdb_sqlparse._classify import KIND_ORDER, Result, classify, first_word
from tdb_sqlparse._lexer import WS, Mode, prepare, scan
from tdb_sqlparse._script import parse_script
from tdb_sqlparse._strict import Token, is_word, statement_name, tokens

_MYSQL = (Engine.MYSQL, Engine.MARIADB)
_MAX_COND_DEPTH = 32
_HEADS = frozenset({"SET", "PREPARE", "EXECUTE"})
_COMPARE = frozenset({"=", "<>", "!=", "<", "<=", ">", ">=", "<=>"})
_BOOL_WORDS = frozenset({"AND", "OR", "XOR"})
_EXEC_OR_HINT = re.compile(r"/\*(?:[!+]|[Mm]!)")
# MariaDB deja preparar casi todo (USE, SET STATEMENT...): lo preparable es lista cerrada.
_PREPARABLE = frozenset(
    {"SELECT", "WITH", "INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "ALTER", "DROP",
     "TRUNCATE", "RENAME", "SHOW", "DO"}
)  # fmt: skip
# Usuarios y roles llevan contraseñas que el historial no redacta dentro de un literal.
_ACCOUNTS = re.compile(r"(?:CREATE(?:\s+OR\s+REPLACE)?|ALTER|DROP|RENAME)\s+(?:USER|ROLE)\b", re.I)


@dataclass(frozen=True, slots=True)
class _Assign:
    var: str
    branches: tuple[str, ...]
    reads: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Prepare:
    name: str
    var: str | None
    literal: str | None


@dataclass(frozen=True, slots=True)
class _Execute:
    name: str


class _Reject(Exception):
    """La sentencia no tiene una de las formas cerradas."""


class _Cursor:
    def __init__(self, items: list[Token]) -> None:
        self._items = items
        self._pos = 0
        self.reads: list[str] = []

    @property
    def done(self) -> bool:
        return self._pos >= len(self._items)

    def peek(self) -> Token:
        return ("end", "") if self.done else self._items[self._pos]

    def take(self) -> Token:
        token = self.peek()
        self._pos += 1
        return token

    def word(self, word: str) -> bool:
        if not is_word(self.peek(), word):
            return False
        self._pos += 1
        return True

    def op(self, *ops: str) -> bool:
        kind, value = self.peek()
        if kind != "op" or value not in ops:
            return False
        self._pos += 1
        return True

    def need(self, ok: bool) -> None:
        if not ok:
            raise _Reject

    def var(self) -> str:
        kind, value = self.take()
        self.need(kind == "var")
        return value.lower()

    def name(self) -> str:
        found = statement_name(self.take())
        if found is None:
            raise _Reject
        return found

    def literal(self) -> str:
        """Contenido de un literal de comillas simples; solo `''` se decodifica."""
        kind, value = self.take()
        self.need(kind == "str")
        body = value[1:-1].replace("''", "'")
        self.need('"' not in body and _EXEC_OR_HINT.search(body) is None)
        return body

    def operand(self) -> None:
        if self.op("-"):
            self.need(self.take()[0] == "num")
            return
        kind, value = self.take()
        self.need(kind in ("var", "num"))
        if kind == "var":
            self.reads.append(value.lower())

    def condition(self, depth: int = 0) -> None:
        self.need(depth <= _MAX_COND_DEPTH)
        while True:
            while self.word("NOT"):
                pass
            if self.op("("):
                self.condition(depth + 1)
                self.need(self.op(")"))
            else:
                self.operand()
                if self.op(*_COMPARE):
                    self.operand()
                elif self.word("IS"):
                    self.word("NOT")
                    self.need(self.word("NULL"))
            kind, value = self.peek()
            if not (self.op("&&", "||") or (kind == "word" and value.upper() in _BOOL_WORDS)):
                return
            if kind == "word":
                self.take()

    def value(self) -> tuple[str, ...]:
        if self.word("IF"):
            self.need(self.op("("))
            self.condition()
            self.need(self.op(","))
            first = self.literal()
            self.need(self.op(","))
            second = self.literal()
            self.need(self.op(")"))
            return first, second
        if self.word("CASE"):
            return self.case()
        return (self.literal(),)

    def case(self) -> tuple[str, ...]:
        simple = not is_word(self.peek(), "WHEN")
        if simple:
            self.operand()
        branches: list[str] = []
        while self.word("WHEN"):
            if simple:
                self.operand()
            else:
                self.condition()
            self.need(self.word("THEN"))
            branches.append(self.literal())
        self.need(bool(branches) and self.word("ELSE"))
        branches.append(self.literal())
        self.need(self.word("END"))
        return tuple(branches)


def _link(text: str) -> _Assign | _Prepare | _Execute | None:
    found = tokens(text, _HEADS)
    if found is None:
        return None
    cur = _Cursor(found)
    head = cur.take()[1].upper()
    try:
        link: _Assign | _Prepare | _Execute
        if head == "SET":
            var = cur.var()
            cur.need(cur.op("=", ":="))
            branches = cur.value()
            link = _Assign(var, branches, tuple(cur.reads))
        elif head == "PREPARE":
            name = cur.name()
            cur.need(cur.word("FROM"))
            if cur.peek()[0] == "var":
                link = _Prepare(name, cur.var(), None)
            else:
                link = _Prepare(name, None, cur.literal())
        else:
            name = cur.name()
            if cur.word("USING"):
                cur.var()
                while cur.op(","):
                    cur.var()
            link = _Execute(name)
        cur.need(cur.done)
    except _Reject:
        return None
    return link


def _branch(sql: str, engine: Engine) -> Result | None:
    """Clasifica el texto que se preparará; None si no es exactamente una sentencia clara."""
    found = parse_script(sql, engine)
    if len(found) != 1 or found[0].text != sql.strip(WS) or Risk.UNCLASSIFIED in found[0].risks:
        return None
    clean = prepare(found[0].text, False).clean
    if first_word(clean) not in _PREPARABLE or _ACCOUNTS.match(clean):
        return None
    # Fuera de comillas y comentarios solo ASCII: una conversión de charset podría volverlo `?`.
    code = list(found[0].text)
    for a, b, _ in scan(found[0].text, False, Mode(backslash=True), split=False).spans:
        code[a:b] = " " * (b - a)
    if not "".join(code).isascii():
        return None
    result = classify(found[0].text, False, level=1)
    return None if Risk.UNCLASSIFIED in result.risks else result


def _prepared_result(
    statements: Sequence[Statement], index: int, link: _Prepare, engine: Engine
) -> Result | None:
    """Unión de lo que puede preparar `link`; None si el origen no es cerrado y contiguo."""
    if link.literal is not None:
        branches: tuple[str, ...] = (link.literal,)
    else:
        if index == 0 or statements[index - 1].risks:
            return None
        source = _link(statements[index - 1].text)
        if not isinstance(source, _Assign) or source.var != link.var:
            return None
        branches = source.branches
    risks: set[Risk] = set()
    tables: set[str] = set()
    kinds: list[StatementKind] = []
    for sql in branches:
        result = _branch(sql, engine)
        if result is None:
            return None
        risks |= result.risks
        tables |= set(result.tables)
        kinds.append(result.kind)
    kind = max(kinds, key=KIND_ORDER.index)
    return Result(kind, frozenset(risks), tuple(sorted(tables)))


def resolve_prepared(statements: Sequence[Statement], engine: Engine) -> tuple[Statement, ...]:
    """Reclasifica los PREPARE/EXECUTE de formas cerradas dentro de lo que SE VA A EJECUTAR.

    `statements` debe ser exactamente la secuencia que se enviará, en orden. Un PREPARE
    resuelto queda sin riesgos; el EXECUTE inmediatamente posterior toma la unión de riesgos y
    tablas de todas las ramas y el kind más severo. Todo lo demás queda igual (falla cerrado).
    Solo MySQL y MariaDB.
    """
    original = tuple(statements)
    engine = Engine(engine)
    if engine not in _MYSQL:
        return original
    try:
        return _resolve(original, engine)
    except Exception:  # noqa: BLE001
        return original


def _resolve(statements: tuple[Statement, ...], engine: Engine) -> tuple[Statement, ...]:
    out = list(statements)
    ready: dict[int, tuple[str, Result]] = {}
    for i, st in enumerate(statements):
        if st.kind is not StatementKind.OTHER or st.risks != (Risk.UNCLASSIFIED,):
            continue
        link = _link(st.text)
        if isinstance(link, _Prepare):
            result = _prepared_result(statements, i, link, engine)
            if result is not None:
                ready[i] = (link.name, result)
                out[i] = replace(st, risks=(), tables=())
        elif isinstance(link, _Execute):
            previous = ready.get(i - 1)
            if previous is not None and previous[0] == link.name:
                result = previous[1]
                risks = tuple(r for r in Risk if r in result.risks)
                out[i] = replace(st, kind=result.kind, risks=risks, tables=result.tables)
    return tuple(out)


# ---- dependencias de ejecución (lectura amplia: de más solo aborta antes) ----

_NAME = r"""(`(?:[^`]|``)*+`|[^\s`'"@]+)"""
_VARIABLE = r"""(?<!@)@(?:[\w.$]+|`[^`]*`|'[^']*'|"[^"]*")"""
_PREPARE = re.compile(rf"PREPARE(?![\w$])\s*{_NAME}\s*FROM(?![\w$])(.*)", re.I | re.S)
_EXECUTE = re.compile(rf"EXECUTE(?![\w$])\s*{_NAME}(.*)", re.I | re.S)
_VAR = re.compile(_VARIABLE)
_CHAINED = re.compile(r"PREPARE|EXECUTE", re.I)
_PIECE = re.compile(rf"{_VARIABLE}|:=|[<>!]=|<=>|[=(),]|[\w$]+|\S")


def prepared_dependencies(
    statements: Sequence[Statement], engine: Engine
) -> dict[int, tuple[int, ...]]:
    """Índice de sentencia -> índices anteriores sin cuyo éxito no puede ejecutarse.

    Un EXECUTE depende del último PREPARE de su nombre; PREPARE, EXECUTE ... USING y el SET
    de una cadena dependen de la última asignación de cada variable que leen. Si una de ellas
    falló, el servidor conservaría un valor o una sentencia anterior desconocidos. Cubre
    también las cadenas sin resolver. Si no puede analizar, todo depende de todo lo anterior.
    """
    if Engine(engine) not in _MYSQL:
        return {}
    if not any(_CHAINED.search(s.text) for s in statements):
        return {}
    try:
        return _dependencies(statements)
    except Exception:  # noqa: BLE001
        return {i: tuple(range(i)) for i in range(1, len(statements))}


def _dependencies(statements: Sequence[Statement]) -> dict[int, tuple[int, ...]]:
    out: dict[int, tuple[int, ...]] = {}
    assigned: dict[str, int] = {}
    prepared: dict[str, int] = {}
    codes = [prepare(s.text, False).clean for s in statements]
    for i, (st, code) in enumerate(zip(statements, codes, strict=True)):
        needs: set[int] = set()
        reads: list[str] = []
        if m := _PREPARE.match(code):
            reads = _reads(m.group(2))
            prepared[_plain_name(m.group(1))] = i
        elif m := _EXECUTE.match(code):
            reads = _reads(m.group(2))
            if (j := prepared.get(_plain_name(m.group(1)))) is not None:
                needs.add(j)
        elif isinstance(link := _link(st.text), _Assign) and i + 1 < len(codes):
            # La condición de un IF/CASE solo cuenta si ese SET alimenta el PREPARE siguiente.
            source = _PREPARE.match(codes[i + 1])
            if source and link.var in _reads(source.group(2)):
                reads = list(link.reads)
        needs |= {assigned[v] for v in reads if v in assigned}
        if needs:
            out[i] = tuple(sorted(needs))
        for var in _targets(code):
            assigned[var] = i
    return out


def _plain_name(name: str) -> str:
    return name.strip("`").casefold()


def _variable(found: str) -> str:
    return "@" + found[1:].strip("`'\"").casefold()


def _reads(code: str) -> list[str]:
    return [_variable(v) for v in _VAR.findall(code)]


def _targets(code: str) -> set[str]:
    """Variables que la sentencia puede asignar (`:=`, `SET @v =`, `INTO @v`)."""
    if "@" not in code:
        return set()
    chars = list(code)
    for a, b, kind in scan(code, False, Mode(backslash=True), split=False).spans:
        if kind == "s" and code[a - 1 : a] != "@":
            chars[a:b] = " " * (b - a)
    parts = _PIECE.findall("".join(chars))
    is_set = bool(parts) and parts[0].upper() == "SET"
    out: set[str] = set()
    depth = 0
    into = False
    for i, part in enumerate(parts):
        after = parts[i + 1] if i + 1 < len(parts) else ""
        if part == "(":
            depth += 1
        elif part == ")":
            depth -= 1
        if part.startswith("@"):
            if into or after == ":=" or (is_set and depth == 0 and after == "="):
                out.add(_variable(part))
        elif part != ",":
            into = part.upper() == "INTO"
    return out
