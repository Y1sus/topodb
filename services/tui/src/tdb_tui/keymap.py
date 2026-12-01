# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tabla de atajos (acción -> teclas) de la tui y su conversión a bindings de Textual.
"""Atajos de la tui como datos.

`ctrl+enter` y `super+enter` (cmd+enter) dependen de la terminal: muchas no envían una
secuencia distinta de `enter`. `f5` y `ctrl+e` son la alternativa universal. Verifica con
`uvx --from textual-dev textual keys`. `keymap.toml` sobrescribe teclas por acción
(`read_keymap_file`); cualquier error devuelve los atajos de fábrica y el mensaje.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from tdb_config import ConfigError
from textual.binding import Binding
from textual.keys import (
    KEY_NAME_REPLACEMENTS,
    Keys,
    _character_to_key,
    key_to_character,
)

KEYMAP: dict[str, tuple[str, ...]] = {
    "execute": ("ctrl+enter", "f5", "ctrl+e", "super+enter"),
    "execute_all": ("f6",),
    "cancel_run": ("escape",),
    "toggle_comment": ("ctrl+slash", "ctrl+underscore", "ctrl+shift+7"),
    "new_tab": ("ctrl+n",),
    "close_tab": ("ctrl+w",),
    "prev_tab": ("alt+ctrl+left",),
    "next_tab": ("alt+ctrl+right",),
    "move_tab_left": ("alt+ctrl+shift+left",),
    "move_tab_right": ("alt+ctrl+shift+right",),
    "notifications": ("f10",),
    "next_mark": ("alt+n",),
    "prev_mark": ("alt+p",),
    "mark_detail": ("alt+i",),
    "toggle_sidebar": ("ctrl+b",),
    "focus_left": ("alt+h",),
    "focus_down": ("alt+j",),
    "focus_up": ("alt+k",),
    "focus_right": ("alt+l",),
    "reconnect": ("ctrl+r", "alt+shift+r"),
    "next_page": ("f8",),
    "export_csv": ("f2",),
    "export_json": ("f3",),
    "export_all": ("ctrl+shift+e",),
    "history": ("f9",),
    "explain": ("f7",),
    "explain_analyze": ("shift+f7",),
    "schema_diff": ("ctrl+shift+d",),
    "complete": ("ctrl+space", "ctrl+@"),
    "toggle_editor_mode": ("alt+v",),
    "forget_password": ("ctrl+shift+f",),
    "connections": ("alt+c",),
    "pick_database": ("f4",),
    "help": ("f1",),
    "quit": ("ctrl+q",),
    "toggle_data_panel": ("ctrl+shift+b", "alt+d"),
    "data_reload": ("alt+r",),
    "data_prev_page": ("alt+left",),
    "data_next_page": ("alt+right",),
    "copy_cell": ("c",),
    "copy_row": ("C",),
    "sort_column": ("o",),
    "copy_selection": ("ctrl+c",),
    "select_all_cells": ("ctrl+a",),
    "submit_edits": ("ctrl+s",),
    "revert_edits": ("ctrl+z",),
    "set_null": ("ctrl+0", "alt+0"),
}

DESCRIPTIONS: dict[str, str] = {
    "execute": "Ejecutar",
    "execute_all": "Ejecutar todo",
    "cancel_run": "Cancelar",
    "toggle_comment": "Editor: comentar líneas",
    "new_tab": "Nueva pestaña",
    "close_tab": "Cerrar pestaña",
    "prev_tab": "Pestaña anterior",
    "next_tab": "Pestaña siguiente",
    "move_tab_left": "Mover la pestaña a la izquierda",
    "move_tab_right": "Mover la pestaña a la derecha",
    "notifications": "Centro de notificaciones",
    "next_mark": "Editor: ir a la siguiente sentencia con ✗ o ⚠",
    "prev_mark": "Editor: ir a la sentencia anterior con ✗ o ⚠",
    "mark_detail": "Editor: detalle de la marca de la línea",
    "toggle_sidebar": "Barra lateral",
    "focus_left": "Foco: panel de la izquierda",
    "focus_down": "Foco: panel de abajo",
    "focus_up": "Foco: panel de arriba",
    "focus_right": "Foco: panel de la derecha",
    "reconnect": "Reconectar",
    "next_page": "Página siguiente",
    "export_csv": "Exportar CSV",
    "export_json": "Exportar JSON",
    "export_all": "Exportar todo el resultado",
    "history": "Historial",
    "explain": "EXPLAIN",
    "explain_analyze": "EXPLAIN ANALYZE (ejecuta)",
    "schema_diff": "Comparar esquemas",
    "complete": "Autocompletar",
    "toggle_editor_mode": "Alternar editor vim/normal",
    "forget_password": "Olvidar contraseña guardada",
    "connections": "Gestor de conexiones",
    "pick_database": "Elegir base de datos",
    "help": "Ayuda",
    "quit": "Salir",
    "toggle_data_panel": "Mostrar u ocultar el panel de datos",
    "data_reload": "Panel de datos: recargar",
    "data_prev_page": "Panel de datos: página anterior",
    "data_next_page": "Panel de datos: página siguiente",
    "copy_cell": "Copiar celda",
    "copy_row": "Copiar fila",
    "sort_column": "Ordenar columna",
    "copy_selection": "Copiar la selección con el formato por defecto",
    "select_all_cells": "Cuadrícula: seleccionar todo lo cargado",
    "submit_edits": "Datos: enviar cambios (editar celda: F2, Enter o doble clic)",
    "revert_edits": "Datos: descartar cambios pendientes",
    "set_null": "Datos: poner NULL en la celda que se edita",
}

FOOTER: frozenset[str] = frozenset(
    {"execute", "execute_all", "cancel_run", "new_tab", "close_tab", "next_page", "help", "quit"}
)
TABLE_ACTIONS: tuple[str, ...] = ("copy_cell", "copy_row", "sort_column")
DATA_ACTIONS: tuple[str, ...] = ("data_reload", "data_prev_page", "data_next_page")
EDIT_ACTIONS: tuple[str, ...] = ("submit_edits", "revert_edits", "set_null")
SELECT_ACTIONS: tuple[str, ...] = ("copy_selection", "select_all_cells")
SOFT_ACTIONS: frozenset[str] = frozenset(
    TABLE_ACTIONS + DATA_ACTIONS + EDIT_ACTIONS + SELECT_ACTIONS
)


def make_bindings(
    actions: Iterable[str], keymap: Mapping[str, tuple[str, ...]] = KEYMAP
) -> list[Binding]:
    """Un `Binding` por acción (teclas separadas por coma, `id` = acción para `set_keymap`)."""
    return [
        Binding(
            ",".join(keymap[action]),
            action,
            DESCRIPTIONS[action],
            show=action in FOOTER,
            priority=action not in SOFT_ACTIONS,
            id=action,
        )
        for action in actions
    ]


def help_rows(keymap: Mapping[str, tuple[str, ...]] = KEYMAP) -> list[tuple[str, str]]:
    return [(", ".join(keys), DESCRIPTIONS[action]) for action, keys in keymap.items()]


KEYMAP_FILE = "keymap.toml"
MODIFIERS = frozenset({"alt", "ctrl", "hyper", "meta", "shift", "super"})
NAMED_KEYS = frozenset(
    k.value.rpartition("+")[2] for k in Keys if not k.value.startswith("<")
) | frozenset(KEY_NAME_REPLACEMENTS.values())  # `slash`, `underscore`: así las emite Textual
Loader = Callable[[Path, Collection[str]], Mapping[str, Iterable[str]]]


def normalize_key(key: str) -> str:
    """Forma canónica de Textual (modificadores ordenados, tecla al final) o `ValueError`."""
    *mods, base = key.strip().lower().split("+")
    bad = [m for m in mods if m not in MODIFIERS]
    if bad:
        hint = " (cmd se escribe super)" if "cmd" in bad else ""
        raise ValueError(f"modificador desconocido: {bad[0]}{hint}")
    if len(set(mods)) != len(mods):
        raise ValueError(f"modificador repetido en {key!r}")
    if len(base) != 1 and base not in NAMED_KEYS:
        char = key_to_character(base)
        if not char or _character_to_key(char) != base:
            raise ValueError(f"tecla desconocida para Textual: {base!r}")
    if "shift" in mods and len(base) == 1 and base.isalpha() and set(mods) == {"shift"}:
        raise ValueError(
            f"shift+{base} no llega como tal: escribe la mayúscula o usa ctrl+shift+{base}"
        )
    return "+".join([*sorted(mods), base])


@dataclass(frozen=True)
class KeymapState:
    """Atajos efectivos y, si el archivo falló, el error (entonces `keys` es el de fábrica)."""

    keys: dict[str, tuple[str, ...]]
    overrides: dict[str, tuple[str, ...]]
    error: str | None = None
    ok: bool = True


def _line_of(text: str, action: str) -> int | None:
    pattern = re.compile(rf"^\s*\"?{re.escape(action)}\"?\s*=")
    for n, line in enumerate(text.splitlines(), 1):
        if pattern.match(line):
            return n
    return None


def resolve_keymap(
    overrides: Mapping[str, Iterable[str]], text: str = "", file: str = KEYMAP_FILE
) -> dict[str, tuple[str, ...]]:
    """Aplica `overrides` sobre `KEYMAP`; tecla inválida o repetida: `ConfigError`."""
    merged = dict(KEYMAP)
    for action, raw in overrides.items():
        where = ("keys." + action, _line_of(text, action))
        if action not in KEYMAP:
            raise ConfigError(file, where[1], where[0], "acción desconocida")
        try:
            merged[action] = tuple(normalize_key(k) for k in raw)
        except ValueError as exc:
            raise ConfigError(file, where[1], where[0], str(exc)) from exc
        if not merged[action]:
            raise ConfigError(file, where[1], where[0], "lista de teclas vacía")
    owners: dict[str, list[str]] = defaultdict(list)
    for action, keys in merged.items():
        for key in dict.fromkeys(keys):
            owners[key].append(action)
    for key, actions in owners.items():
        if len(actions) > 1:
            culprit = next((a for a in actions if a in overrides), actions[0])
            others = " y ".join(repr(a) for a in actions)
            raise ConfigError(
                file,
                _line_of(text, culprit),
                f"keys.{culprit}",
                f"conflicto: la tecla {key} queda asignada a {others}",
            )
    return merged


def default_loader(config_dir: Path, valid_actions: Collection[str]) -> Mapping[str, Iterable[str]]:
    import tdb_config  # noqa: PLC0415

    return tdb_config.load_keymap(tdb_config.keymap_path(config_dir), valid_actions)


def read_keymap_file(config_dir: Path, loader: Loader | None = None) -> KeymapState:
    """Lee `keymap.toml`; ante cualquier error devuelve los atajos de fábrica y el mensaje."""
    read = loader or default_loader
    try:
        overrides = {a: tuple(k) for a, k in read(config_dir, tuple(KEYMAP)).items()}
        try:
            text = (Path(config_dir) / KEYMAP_FILE).read_text(encoding="utf-8")
        except OSError:
            text = ""
        return KeymapState(resolve_keymap(overrides, text), overrides)
    except ConfigError as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001
        error = f"{KEYMAP_FILE}: no se pudo leer ({type(exc).__name__}: {exc})"
    return KeymapState(dict(KEYMAP), {}, error, ok=False)
