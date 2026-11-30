# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Cambios pendientes del grid de datos en session.toml: guardar por clave original y reaplicar.
"""Sin Textual. Se guarda un JSON ordenado por pestaña: filas por su clave original (texto de cada
valor), el texto original de cada celda editada y el valor nuevo. Al reabrir, una fila que ya no
existe o cuyo valor original cambió se descarta.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from typing import Any

from tdb_tui.edit_model import EditBuffer, editable_value
from tdb_tui.model import cell_text

Text = str | None


class Unsupported(ValueError):
    """Un valor no se puede guardar en JSON sin perder el tipo."""


def _text(value: Any) -> Text:
    return None if value is None else cell_text(value)


def _enc(value: Any) -> Any:
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise Unsupported(type(value).__name__)


def dump_pending(
    buf: EditBuffer, key_cols: Sequence[str], columns: Sequence[str], rows: Sequence[Sequence[Any]]
) -> str:
    """JSON de los pendientes ("" si no hay nada o algún valor no se puede guardar)."""
    if buf.empty:
        return ""
    index = {name: i for i, name in enumerate(columns)}

    def key_of(row: int) -> dict[str, Text]:
        return {c: _text(rows[row][index[c]]) for c in key_cols}

    try:
        data: dict[str, Any] = {
            "u": [
                {
                    "k": key_of(row),
                    "o": {c: _text(rows[row][index[c]]) for c in cells},
                    "v": {c: _enc(v) for c, v in cells.items()},
                }
                for row, cells in sorted(buf.updates.items())
                if row < len(rows)
            ],
            "d": [{"k": key_of(row)} for row in sorted(buf.deletes) if row < len(rows)],
            "i": [{c: _enc(v) for c, v in cells.items()} for cells in buf.inserts],
        }
        return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)
    except (Unsupported, KeyError, IndexError):
        return ""


def _items(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    items = data.get(key, [])
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise ValueError(key)
    return items


def restore_pending(
    raw: str, key_cols: Sequence[str], columns: Sequence[str], rows: Sequence[Sequence[Any]]
) -> tuple[EditBuffer, int]:
    """(buffer reaplicado, cuántos cambios se descartaron). Un JSON roto descarta todo (-1)."""
    buf = EditBuffer()
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("raíz")
        updates, deletes, inserts = _items(data, "u"), _items(data, "d"), _items(data, "i")
    except ValueError:
        return buf, -1
    index = {name: i for i, name in enumerate(columns)}
    where: dict[tuple[Text, ...], int | None] = {}
    if key_cols and all(c in index for c in key_cols):
        for n, row in enumerate(rows):
            sig = tuple(_text(row[index[c]]) for c in key_cols)
            where[sig] = None if sig in where else n  # clave repetida: ambigua, no se reaplica

    def find(key: Any) -> int | None:
        if not isinstance(key, dict) or set(key) != set(key_cols):
            return None
        return where.get(tuple(key[c] for c in key_cols))

    dropped = 0
    for item in updates:
        row, orig, new = find(item.get("k")), item.get("o"), item.get("v")
        valid = (
            row is not None
            and isinstance(orig, dict)
            and isinstance(new, dict)
            and set(orig) == set(new)
            and all(c in index for c in new)
            and all(_text(rows[row][index[c]]) == orig[c] for c in orig)
            and all(editable_value(rows[row][index[c]]) for c in new)
        )
        if valid:
            buf.updates[row] = dict(new)  # type: ignore[index]
        else:
            dropped += 1
    for item in deletes:
        row = find(item.get("k"))
        if row is None:
            dropped += 1
        else:
            buf.updates.pop(row, None)
            buf.deletes.add(row)
    for cells in inserts:
        if all(c in index for c in cells):
            buf.inserts.append(dict(cells))
        else:
            dropped += 1
    return buf, dropped
