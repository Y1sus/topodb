# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Cargadores de psycopg que conservan el texto del servidor: interval, json, jsonb y arreglos.
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import psycopg
from psycopg.adapt import AdaptersMap, Loader
from psycopg.pq import Format
from tdb_contracts import ArrayText, JsonText, ServerText

from tdb_driver.values import to_stable


class _IntervalText(Loader):
    """`interval` tal como lo escribe el servidor: `timedelta` pierde los meses y los años.

    La salida es ASCII con cualquier `IntervalStyle`.
    """

    def load(self, data: Any) -> str:
        return bytes(data).decode("ascii")


# Adaptadores para `nested()`: con los de la conexión, los elementos de `jsonb[]` serían texto.
_NESTED = AdaptersMap(psycopg.adapters)
_NESTED.register_loader("interval", _IntervalText)


class _NestedContext:
    def __init__(self, connection: Any) -> None:
        self.adapters = _NESTED
        self.connection = connection


def _codec(connection: Any) -> str:
    """SQL_ASCII (bytes sin codificación declarada) y lo que Python no tiene se leen como UTF-8."""
    if connection is None:
        return "utf-8"
    try:
        name = connection.info.encoding
    except psycopg.NotSupportedError:
        return "utf-8"
    return "utf-8" if name == "ascii" else name


def _nested_parser(inner: Loader, codec: str) -> Callable[[str], Any]:
    def parse(text: str) -> Any:
        return to_stable(inner.load(text.encode(codec)))

    return parse


class _ServerTextLoader(Loader):
    """Entrega `kind` con el texto; el cargador original solo corre si se pide `nested()`."""

    kind: type[ServerText]
    original: type[Loader]

    def __init__(self, oid: int, context: Any = None) -> None:
        super().__init__(oid, context)
        # Se crea ya: toma DateStyle y zona del momento de la lectura.
        inner = self.original(oid, _NestedContext(self.connection))
        self._codec = _codec(self.connection)
        # `json.loads` sobre bytes solo entiende Unicode, sea cual sea `client_encoding`.
        self._parse = _nested_parser(inner, "utf-8" if self.kind is JsonText else self._codec)

    def load(self, data: Any) -> ServerText | bytes:
        raw = bytes(data)
        try:
            text = raw.decode(self._codec)
        except UnicodeDecodeError:
            return raw  # bytes ajenos a la codificación (SQL_ASCII): se ven como binario
        return self.kind(text, self._parse)


def _server_text_loaders() -> dict[int, type[Loader]]:
    json_oids = {_NESTED.types[name].oid for name in ("json", "jsonb")}
    array_oids = {t.array_oid for t in psycopg.postgres.types if t.array_oid}
    out: dict[int, type[Loader]] = {}
    for oid in sorted(json_oids | array_oids):
        original = _NESTED.get_loader(oid, Format.TEXT)
        if original is None:
            continue
        kind = JsonText if oid in json_oids else ArrayText
        attrs = {"kind": kind, "original": original}
        out[oid] = type(f"_{kind.__name__}{oid}", (_ServerTextLoader,), attrs)
    return out


# Una sola vez por proceso: las clases registradas en la extensión C no se liberan.
_SERVER_TEXT = _server_text_loaders()


def register_loaders(adapters: AdaptersMap) -> None:
    """Solo en los adaptadores de una conexión; los globales de psycopg no se tocan.

    Los arreglos de enums, dominios y otros tipos de usuario ya llegan como texto.
    """
    adapters.register_loader("interval", _IntervalText)
    for oid, loader in _SERVER_TEXT.items():
        adapters.register_loader(oid, loader)
