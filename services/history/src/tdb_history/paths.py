# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ruta por defecto del archivo SQLite del historial.
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

FILENAME = "history.sqlite"


def default_path(env: Mapping[str, str] | None = None) -> Path:
    e = os.environ if env is None else env
    if d := e.get("TDB_DATA_DIR"):
        return Path(d).expanduser() / FILENAME
    xdg = e.get("XDG_DATA_HOME")
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "tdb" / FILENAME
    home = e.get("HOME")
    base = Path(home) if home else Path.home()
    return base / ".local" / "share" / "tdb" / FILENAME
