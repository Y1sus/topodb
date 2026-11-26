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
_CSI_U_FORM = re.compile(r"\x1b\[(\d+);(\d+)u")
_ALT, _SHIFT = 2, 1  # bits de (modificador - 1)
_state = {"installed": False}


def translate(sequence: str) -> str:
    """`CSI 27;<mod>;<code> ~` pasa a `CSI <code>;<mod> u`. Con alt, una letra mayúscula (tmux
    manda `alt+R` por `alt+shift+r`) pasa a minúscula y suma shift. Lo demás queda igual."""
    if match := _XTERM_FORM.fullmatch(sequence):
        mod, code = int(match.group(1)), int(match.group(2))
    elif match := _CSI_U_FORM.fullmatch(sequence):
        code, mod = int(match.group(1)), int(match.group(2))
    else:
        return sequence
    if ord("A") <= code <= ord("Z") and mod > 0 and (mod - 1) & _ALT:
        code = ord(chr(code).lower())
        mod = ((mod - 1) | _SHIFT) + 1
    return f"\x1b[{code};{mod}u"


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
