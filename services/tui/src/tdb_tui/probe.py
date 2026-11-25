# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Sondeo de teclas: muestra los bytes crudos que llegan a la app y el nombre que les da tdb.
from __future__ import annotations

import os
import select
import sys
import termios
import tty

from tdb_tui import terminal_keys

INTERESTING = {
    b"\r": "enter simple (la terminal NO distingue ctrl+enter)",
    b"\n": "ctrl+j / ctrl+enter sin protocolo",
    b"\x1b[13;5u": "ctrl+enter (kitty/csi-u)",
    b"\x1b[27;5;13~": "ctrl+enter (modifyOtherKeys; tdb lo traduce)",
}


def describe(data: bytes) -> str:
    known = INTERESTING.get(data)
    if known:
        return known
    text = data.decode("utf-8", "replace")
    return f"traducido: {terminal_keys.translate(text)!r}" if text.startswith("\x1b[") else ""


def run() -> int:
    if not sys.stdin.isatty():
        sys.stderr.write("el sondeo necesita una terminal interactiva\n")
        return 1
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    sys.stdout.write("Pulsa ctrl+enter, shift+enter, f5, ctrl+e. `q` sale.\r\n")
    sys.stdout.write(
        f"TMUX={'sí' if os.environ.get('TMUX') else 'no'} TERM={os.environ.get('TERM')}\r\n"
    )
    sys.stdout.flush()
    terminal_keys.request_extended_keys()
    try:
        tty.setraw(fd)
        while True:
            if not select.select([fd], [], [], 30)[0]:
                break
            data = os.read(fd, 64)
            if data == b"q":
                break
            sys.stdout.write(f"{data!r:<28} {describe(data)}\r\n")
            sys.stdout.flush()
    finally:
        terminal_keys.release_extended_keys()
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
    return 0
