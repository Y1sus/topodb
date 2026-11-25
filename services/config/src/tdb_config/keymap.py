# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Carga y validación de keymap.toml (atajos personalizables), solo sintaxis de teclas.
from __future__ import annotations

import re
from collections.abc import Collection
from pathlib import Path
from typing import Any

from tdb_contracts import SCHEMA_VERSION

from tdb_config.errors import ConfigError
from tdb_config.io import parse_toml, read_text
from tdb_config.locate import locate_key
from tdb_config.paths import KEYMAP_FILE

TOP_KEYS = frozenset({"schema_version", "keys"})
KEY_RE = re.compile(r"^[a-z0-9_]+(\+[a-z0-9_]+)*$")


def keymap_path(config_dir: Path) -> Path:
    return config_dir / KEYMAP_FILE


def _fail(text: str, file: str, parts: tuple[str, ...], message: str) -> ConfigError:
    return ConfigError(file, locate_key(text, parts), ".".join(parts), message)


def _version(text: str, file: str, data: dict[str, Any]) -> None:
    if "schema_version" not in data:
        return
    found = data["schema_version"]
    parts = ("schema_version",)
    if type(found) is not int:
        raise _fail(text, file, parts, "se esperaba un entero")
    if found > SCHEMA_VERSION:
        raise _fail(
            text,
            file,
            parts,
            f"versión {found} más nueva que la soportada ({SCHEMA_VERSION}), actualiza tdb",
        )
    if found < 1:
        raise _fail(text, file, parts, "la versión debe ser 1 o mayor")


def _normalize(text: str, file: str, parts: tuple[str, ...], raw: Any) -> str:
    if not isinstance(raw, str):
        raise _fail(text, file, parts, "cada tecla debe ser texto")
    key = raw.strip().lower()
    if not key:
        raise _fail(text, file, parts, "tecla vacía")
    if not KEY_RE.match(key):
        raise _fail(
            text,
            file,
            parts,
            f"tecla con sintaxis inválida: {raw!r} (ej. ctrl+enter, f5, shift+tab)",
        )
    return key


def _keys_of(text: str, file: str, action: str, value: Any) -> tuple[str, ...]:
    parts = ("keys", action)
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise _fail(text, file, parts, "se esperaba una lista de teclas o un texto")
    if not value:
        raise _fail(text, file, parts, "lista de teclas vacía")
    out: list[str] = []
    for raw in value:
        key = _normalize(text, file, parts, raw)
        if key in out:
            raise _fail(text, file, parts, f"tecla repetida en la acción: {key}")
        out.append(key)
    return tuple(out)


def loads_keymap(
    text: str, valid_actions: Collection[str], file: str = KEYMAP_FILE
) -> dict[str, tuple[str, ...]]:
    data = parse_toml(text, file)
    for key in data:
        if key not in TOP_KEYS:
            raise _fail(text, file, (str(key),), "campo desconocido")
    _version(text, file, data)
    table = data.get("keys", {})
    if not isinstance(table, dict):
        raise _fail(text, file, ("keys",), "se esperaba una tabla de atajos")
    valid = sorted(valid_actions)
    out: dict[str, tuple[str, ...]] = {}
    owner: dict[str, str] = {}
    for action, value in table.items():
        if action not in valid_actions:
            raise _fail(
                text,
                file,
                ("keys", str(action)),
                f"acción desconocida; válidas: {', '.join(valid)}",
            )
        out[action] = _keys_of(text, file, action, value)
        for key in out[action]:
            if key in owner:
                raise _fail(
                    text,
                    file,
                    ("keys", action),
                    f"conflicto: la tecla {key} ya está asignada a {owner[key]!r} y a {action!r}",
                )
            owner[key] = action
    return out


def load_keymap(path: Path, valid_actions: Collection[str]) -> dict[str, tuple[str, ...]]:
    path = Path(path)
    text = read_text(path)
    return {} if text is None else loads_keymap(text, valid_actions, path.name)
