# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Resolución del directorio y archivos de configuración de tdb.
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

CONNECTIONS_FILE = "connections.toml"
POLICIES_FILE = "policies.toml"
KEYMAP_FILE = "keymap.toml"


def config_dir(env: Mapping[str, str], home: Path) -> Path:
    """TDB_CONFIG_DIR, luego XDG_CONFIG_HOME/tdb (solo absoluta), luego ~/.config/tdb."""
    explicit = env.get("TDB_CONFIG_DIR", "")
    if explicit:
        return Path(explicit)
    xdg = env.get("XDG_CONFIG_HOME", "")
    if xdg and Path(xdg).is_absolute():
        return Path(xdg) / "tdb"
    return home / ".config" / "tdb"


def default_config_dir() -> Path:
    return config_dir(os.environ, Path.home())


def connections_path(directory: Path | None = None) -> Path:
    return (directory or default_config_dir()) / CONNECTIONS_FILE


def policies_path(directory: Path | None = None) -> Path:
    return (directory or default_config_dir()) / POLICIES_FILE
