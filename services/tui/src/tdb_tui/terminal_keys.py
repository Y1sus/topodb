# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Teclas bajo tmux: traduce modifyOtherKeys (CSI 27;m;c ~) al formato que Textual entiende.
from __future__ import annotations

import os
import re
import sys
from typing import Any

from textual._xterm_parser import XTermParser

MODIFY_OTHER_KEYS_ON = "\x1b[>4;2m"
MODIFY_OTHER_KEYS_OFF = "\x1b[>4;0m"
_XTERM_FORM = re.compile(r"\x1b\[27;(\d+);(\d+)~")
_state = {"installed": False}


def translate(sequence: str) -> str:
    """`CSI 27;<mod>;<code> ~` pasa a `CSI <code>;<mod> u`; cualquier otra secuencia queda igual."""
    match = _XTERM_FORM.fullmatch(sequence)
    return sequence if match is None else f"\x1b[{match.group(2)};{match.group(1)}u"


def install() -> None:
    """Parchea el analizador de Textual una sola vez: sin esto `ctrl+enter` llega como `ctrl+`."""
    if _state["installed"]:
        return
    original = XTermParser._parse_extended_key

    def parse(self: Any, sequence: str) -> Any:
        return original(self, translate(sequence))

    XTermParser._parse_extended_key = parse  # type: ignore[method-assign]
    _state["installed"] = True


def request_extended_keys() -> None:
    """Bajo tmux (`extended-keys on`) las teclas con modificador solo llegan si la app las pide."""
    if os.environ.get("TMUX") and sys.__stdout__ is not None and sys.__stdout__.isatty():
        sys.__stdout__.write(MODIFY_OTHER_KEYS_ON)
        sys.__stdout__.flush()


def release_extended_keys() -> None:
    if os.environ.get("TMUX") and sys.__stdout__ is not None and sys.__stdout__.isatty():
        sys.__stdout__.write(MODIFY_OTHER_KEYS_OFF)
        sys.__stdout__.flush()
