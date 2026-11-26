# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eventos y modos del motor de edición modal: dataclasses inmutables que la tui interpreta.
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
    NORMAL = "NORMAL"
    INSERT = "INSERT"
    VISUAL = "VISUAL"
    VISUAL_LINE = "VISUAL_LINE"
    COMMAND = "COMMAND"
    REPLACE = "REPLACE"


@dataclass(frozen=True)
class TextChanged:
    pass


@dataclass(frozen=True)
class CursorMoved:
    pass


@dataclass(frozen=True)
class ModeChanged:
    mode: Mode


@dataclass(frozen=True)
class SaveRequested:
    pass


@dataclass(frozen=True)
class QuitRequested:
    force: bool = False


@dataclass(frozen=True)
class ExecuteRequested:
    pass


@dataclass(frozen=True)
class Beep:
    pass


Event = (
    TextChanged
    | CursorMoved
    | ModeChanged
    | SaveRequested
    | QuitRequested
    | ExecuteRequested
    | Beep
)
