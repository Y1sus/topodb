# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Helpers puros de la tui: colores de ambiente, formato de celdas, orden y SQL de ayuda.
from __future__ import annotations

import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from rich.text import Text
from tdb_contracts import Connection, Engine, Environment, JsonText, Policy
from textual.color import Color

from tdb_tui.theme import NEUTRAL, PROD_FALLBACK

DEFAULT_COLOR = NEUTRAL
PROD_COLOR = PROD_FALLBACK
NULL_TEXT = "NULL"
NULL_CELL = "<null>"
MAX_CELL = 200
# controles C0 y C1, DEL, separadores U+2028/9 y marcas bidi: nunca salen tal cual a la terminal
UNSAFE_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]"
)
_BREAKS = {"\n": ("↵", "\\n"), "\t": ("⇥", "\\t"), "\r": ("␍", "\\r")}
_JSON_NUMBER = re.compile(
    r"[ \t\n\r]*(-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)[ \t\n\r]*"
)
MAX_NUMBER_TEXT = 1100
MAX_NUMBER_EXPONENT = 1000


def parse_color(value: str, fallback: str = DEFAULT_COLOR) -> Color:
    try:
        return Color.parse(value)
    except Exception:  # noqa: BLE001
        return Color.parse(fallback)


def is_production(env: Environment | None, policy: Policy | None) -> bool:
    if policy is not None and policy.read_only:
        return True
    if env is None:
        return False
    if "prod" in env.name.lower() or "prod" in env.policy.lower():
        return True
    color = parse_color(env.color)
    return color.r >= 200 and color.g <= 80 and color.b <= 80


def env_color(env: Environment | None, policy: Policy | None) -> str:
    """Color hex del ambiente; producción sin color usable cae a rojo."""
    if env is None:
        return DEFAULT_COLOR
    color = parse_color(env.color, PROD_COLOR if is_production(env, policy) else DEFAULT_COLOR)
    return color.hex6


def display(value: Any) -> str:
    """Texto de un valor tal cual está guardado (NULL y binarios en hexadecimal)."""
    if value is None:
        return NULL_TEXT
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "0x" + bytes(value).hex()
    return str(value)


def _marker(char: str, ascii_only: bool) -> str:
    if char in _BREAKS:
        return _BREAKS[char][ascii_only]
    code = ord(char)
    if ascii_only:
        return f"\\x{code:02x}" if code < 256 else f"\\u{code:04x}"
    if code < 32:
        return chr(0x2400 + code)  # símbolos de control: ␀, ␛...
    return "␡" if code == 127 else f"<U+{code:04X}>"


def literal_lines(text: str) -> str:
    """`text` ajeno para un registro de varias líneas: conserva los saltos, abre los
    tabuladores y marca el resto de controles."""
    flat = text.replace("\r\n", "\n").replace("\t", "    ")
    return UNSAFE_RE.sub(lambda m: "\n" if m[0] == "\n" else _marker(m[0], False), flat)


def visible_text(
    text: str,
    quiet: str,
    *,
    ascii_only: bool = False,
    style: str = "",
    limit: int | None = None,
) -> Text:
    """`text` literal (nunca marcado). Cada carácter de `UNSAFE_RE` sale como un marcador con el
    estilo `quiet`; `limit` recorta lo mostrado con `…` sin partir un marcador."""
    if limit is not None:
        text = text[: limit + 1]  # cada carácter ocupa al menos uno: no hace falta mirar más
    if UNSAFE_RE.search(text) is None:
        if limit is not None and len(text) > limit:
            text = text[: limit - 1] + "…"
        return Text(text, style=style, no_wrap=True, end="")
    pieces: list[tuple[str, bool]] = []
    last = 0
    for found in UNSAFE_RE.finditer(text):
        pieces.append((text[last : found.start()], False))
        pieces.append((_marker(found.group(), ascii_only), True))
        last = found.end()
    pieces.append((text[last:], False))
    cut = limit is not None and sum(len(piece) for piece, _ in pieces) > limit
    room = limit - 1 if limit is not None and cut else None
    out = Text(style=style, no_wrap=True, end="")
    for piece, is_marker in pieces:
        if room is not None:
            if len(piece) > room:
                if not is_marker:
                    out.append(piece[:room])
                break
            room -= len(piece)
        out.append(piece, style=quiet if is_marker else None)
    if cut:
        out.append("…")
    return out


def json_number(value: Any) -> int | Decimal | None:
    """Número de un `JsonText` que es solo un número, sin perder dígitos; si no (también `"5"`,
    `true` o un exponente desmesurado), `None`. Mira el texto: nunca llama a `nested()`."""
    if not isinstance(value, JsonText) or len(value) > MAX_NUMBER_TEXT:
        return None
    found = _JSON_NUMBER.fullmatch(value)
    if found is None:
        return None
    text = found.group(1)
    if text.removeprefix("-").isdigit():
        return int(text)
    try:
        number = Decimal(text)
    except ArithmeticError:
        return None
    fits = number.is_finite() and abs(number.adjusted()) <= MAX_NUMBER_EXPONENT
    return number if fits else None


def sort_key(value: Any) -> tuple[int, int, Any]:
    """Orden total entre None, números, texto y otros tipos (NULL al final)."""
    if value is None:
        return (2, 0, 0)
    if isinstance(value, bool):
        return (0, 0, int(value))
    if isinstance(value, (int, float)):
        return (0, 0, value) if value == value else (0, 1, 0)
    if isinstance(value, str):
        number = json_number(value)
        return (0, 2, value) if number is None else (0, 0, number)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return (0, 3, bytes(value))
    return (0, 4, str(value))


def _js(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def is_mongo(engine: Engine | None) -> bool:
    return engine is Engine.MONGODB


def tables_word(engine: Engine | None) -> str:
    """«colecciones» para MongoDB y «tablas» para el resto."""
    return "colecciones" if is_mongo(engine) else "tablas"


def columns_word(engine: Engine | None) -> str:
    """«campos» para MongoDB y «columnas» para el resto."""
    return "campos" if is_mongo(engine) else "columnas"


def editor_language(engine: Engine | None) -> str:
    """Lenguaje de resaltado del editor: JavaScript para mongosh, SQL para el resto."""
    return "javascript" if is_mongo(engine) else "sql"


def quote_ident(engine: Engine, name: str) -> str:
    if engine is Engine.POSTGRESQL:
        return '"' + name.replace('"', '""') + '"'
    return "`" + name.replace("`", "``") + "`"


def select_100(connection: Connection, table: str, database: str | None) -> str:
    if connection.engine is Engine.MONGODB:
        root = f"db.getSiblingDB({_js(database)})" if database else "db"
        return f"{root}.getCollection({_js(table)}).find({{}}).limit(100);\n"
    parts = [quote_ident(connection.engine, p) for p in (database, table) if p]
    return f"SELECT * FROM {'.'.join(parts)} LIMIT 100;\n"  # noqa: S608


def cell_text(value: Any) -> str:
    """Texto estable de un valor para el portapapeles (NULL -> cadena vacía)."""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)


def tab_title(index: int, connection: Connection | None) -> str:
    """Título de pestaña `Consulta N [conexión]` (sin corchetes si no hay conexión)."""
    base = f"Consulta {index}"
    return f"{base} [{connection.name}]" if connection else base
