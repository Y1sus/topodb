# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Parser estricto de valores y encadenamientos estilo mongosh: no evalúa JavaScript.
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

MAX_DEPTH = 64
HELPERS = frozenset(
    {
        "ObjectId",
        "ISODate",
        "Date",
        "NumberLong",
        "NumberInt",
        "NumberDecimal",
        "UUID",
        "BinData",
        "Timestamp",
        "MinKey",
        "MaxKey",
    }
)
_NUMBER = re.compile(r"0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
_RUNS = {
    "'": re.compile(r"[^'\\\n\r]+"),
    '"': re.compile(r'[^"\\\n\r]+'),
}
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v"}
_HEX = frozenset("0123456789abcdefABCDEF")


class ParseError(Exception):
    """El texto no entra en el subconjunto estricto que se sabe clasificar."""


class _Undefined:
    def __repr__(self) -> str:
        return "undefined"


UNDEFINED = _Undefined()


@dataclass(frozen=True, slots=True)
class Regex:
    pattern: str
    flags: str


@dataclass(frozen=True, slots=True)
class Helper:
    name: str
    args: tuple[Any, ...]


def _is_start(c: str) -> bool:
    return c.isalpha() or c in "_$"


def _is_part(c: str) -> bool:
    return c.isalnum() or c in "_$"


class Parser:
    __slots__ = ("i", "n", "text")

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0
        self.n = len(text)

    def peek(self) -> str:
        return self.text[self.i] if self.i < self.n else ""

    def ws(self) -> None:
        text, n = self.text, self.n
        while self.i < n:
            c = text[self.i]
            if c.isspace():
                self.i += 1
            elif text.startswith("//", self.i):
                while self.i < n and text[self.i] not in "\n\r  ":
                    self.i += 1
            elif text.startswith("/*", self.i):
                j = text.find("*/", self.i + 2)
                if j < 0:
                    raise ParseError("comentario sin cerrar")
                self.i = j + 2
            else:
                break

    def expect(self, ch: str) -> None:
        self.ws()
        if self.peek() != ch:
            raise ParseError(f"se esperaba {ch!r}")
        self.i += 1

    def end(self) -> None:
        self.ws()
        if self.i < self.n:
            raise ParseError("texto sobrante")

    def ident(self) -> str:
        j = self.i
        if j >= self.n or not _is_start(self.text[j]):
            raise ParseError("se esperaba un identificador")
        j += 1
        while j < self.n and _is_part(self.text[j]):
            j += 1
        name, self.i = self.text[self.i : j], j
        return name

    def string(self) -> str:
        text = self.text
        quote = text[self.i]
        run = _RUNS[quote]
        self.i += 1
        out: list[str] = []
        while True:
            m = run.match(text, self.i)
            if m:
                out.append(m.group())
                self.i = m.end()
            c = self.peek()
            if c == quote:
                self.i += 1
                return "".join(out)
            if c != "\\":
                raise ParseError("string sin cerrar")
            self.i += 1
            out.append(self._escape())

    def _escape(self) -> str:
        text = self.text
        c = self.peek()
        if not c:
            raise ParseError("escape incompleto")
        self.i += 1
        if c in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[c]
        if c == "0" and not text[self.i : self.i + 1].isdigit():
            return "\0"
        if c.isdigit():
            raise ParseError("escape octal")
        if c == "x":
            return self._hex(2)
        if c == "u":
            if self.peek() == "{":
                j = text.find("}", self.i)
                digits = text[self.i + 1 : j] if j > 0 else ""
                if not digits or len(digits) > 8 or not set(digits) <= _HEX:
                    raise ParseError("escape unicode inválido")
                code = int(digits, 16)
                if code > 0x10FFFF:
                    raise ParseError("escape unicode fuera de rango")
                self.i = j + 1
                return chr(code)
            return self._hex(4)
        if c == "\r":
            if self.peek() == "\n":
                self.i += 1
            return ""
        if c in "\n  ":
            return ""
        return c

    def _hex(self, count: int) -> str:
        digits = self.text[self.i : self.i + count]
        if len(digits) != count or not set(digits) <= _HEX:
            raise ParseError("escape hexadecimal inválido")
        self.i += count
        return chr(int(digits, 16))

    def number(self) -> int | float:
        m = _NUMBER.match(self.text, self.i)
        if not m:
            raise ParseError("número inválido")
        raw = m.group()
        self.i = m.end()
        if self.i < self.n and _is_part(self.text[self.i]):
            raise ParseError("número seguido de identificador")
        try:
            if raw[:2] in ("0x", "0X"):
                return int(raw, 16)
            return int(raw) if raw.isdigit() else float(raw)
        except ValueError as exc:
            raise ParseError("número fuera de rango") from exc

    def regex(self) -> Regex:
        from tdb_mongoparse._scan import scan_regex

        end = scan_regex(self.text, self.i)
        if end is None:
            raise ParseError("regex sin cerrar")
        raw = self.text[self.i : end]
        body, _, flags = raw[1:].rpartition("/")
        self.i = end
        return Regex(body, flags)

    def value(self, depth: int = 0) -> Any:
        if depth > MAX_DEPTH:
            raise ParseError("anidamiento excesivo")
        self.ws()
        c = self.peek()
        if not c:
            raise ParseError("valor ausente")
        if c == "{":
            return self._object(depth)
        if c == "[":
            return self._array(depth)
        if c in ("'", '"'):
            return self.string()
        if c == "/":
            return self.regex()
        if c in "+-":
            self.i += 1
            self.ws()
            sign = -1 if c == "-" else 1
            if self.peek().isdigit() or self.peek() == ".":
                return sign * self.number()
            if self.ident() == "Infinity":
                return sign * float("inf")
            raise ParseError("signo sin número")
        if c.isdigit() or c == ".":
            return self.number()
        word = self.ident()
        if word == "true":
            return True
        if word == "false":
            return False
        if word == "null":
            return None
        if word == "undefined":
            return UNDEFINED
        if word == "NaN":
            return float("nan")
        if word == "Infinity":
            return float("inf")
        if word == "new":
            self.ws()
            word = self.ident()
        if word not in HELPERS:
            raise ParseError(f"identificador no permitido: {word}")
        self.expect("(")
        return Helper(word, tuple(self.args(depth + 1)))

    def _object(self, depth: int) -> dict[str, Any]:
        self.i += 1
        out: dict[str, Any] = {}
        while True:
            self.ws()
            c = self.peek()
            if c == "}":
                self.i += 1
                return out
            if c in ("'", '"'):
                key = self.string()
            elif c.isdigit():
                key = str(self.number())
            else:
                key = self.ident()
            self.expect(":")
            out[key] = self.value(depth + 1)
            self.ws()
            c = self.peek()
            if c == ",":
                self.i += 1
            elif c != "}":
                raise ParseError("objeto mal formado")

    def _array(self, depth: int) -> list[Any]:
        self.i += 1
        out: list[Any] = []
        while True:
            self.ws()
            c = self.peek()
            if c == "]":
                self.i += 1
                return out
            out.append(self.value(depth + 1))
            self.ws()
            c = self.peek()
            if c == ",":
                self.i += 1
            elif c != "]":
                raise ParseError("array mal formado")

    def args(self, depth: int = 0) -> list[Any]:
        """Argumentos de una llamada; el `(` ya se consumió. Admite coma final."""
        out: list[Any] = []
        while True:
            self.ws()
            if self.peek() == ")":
                self.i += 1
                return out
            out.append(self.value(depth + 1))
            self.ws()
            c = self.peek()
            if c == ",":
                self.i += 1
            elif c != ")":
                raise ParseError("llamada mal formada")

    def chain(self) -> list[tuple[str, Any]]:
        """Operaciones postfijas: ("m", nombre) para `.x` y `["x"]`, ("c", args) para `(..)`."""
        ops: list[tuple[str, Any]] = []
        while True:
            self.ws()
            c = self.peek()
            if c == ".":
                self.i += 1
                self.ws()
                ops.append(("m", self.ident()))
            elif c == "[":
                self.i += 1
                self.ws()
                if self.peek() not in ("'", '"'):
                    raise ParseError('solo se admite ["nombre"]')
                name = self.string()
                self.expect("]")
                ops.append(("m", name))
            elif c == "(":
                self.i += 1
                ops.append(("c", self.args()))
            else:
                return ops


def parse_statement(text: str) -> tuple[str, Any]:
    """("show"|"use", palabra) o ("db", operaciones). ParseError si sale del subconjunto."""
    p = Parser(text)
    p.ws()
    word = p.ident()
    if word in ("show", "use"):
        p.ws()
        arg = p.ident()
        p.end()
        return word, arg
    if word != "db":
        raise ParseError("la sentencia no empieza con db")
    ops = p.chain()
    p.end()
    return "db", ops
