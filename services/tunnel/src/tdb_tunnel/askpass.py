# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Entrega de la passphrase a ssh vía SSH_ASKPASS, sin argv ni logs.
from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

from tdb_tunnel.errors import TunnelError

PASSPHRASE_VAR = "TDB_SSH_PASSPHRASE"  # noqa: S105
HELPER_NAME = "askpass.sh"
# Solo responde a prompts de passphrase: un prompt de password del servidor recibe error.
HELPER_SCRIPT = f"""#!/bin/sh
case "$1" in
  *assphrase*) printf '%s' "${PASSPHRASE_VAR}" ;;
  *) exit 1 ;;
esac
"""


def check_passphrase(passphrase: str) -> None:
    if "\n" in passphrase or "\r" in passphrase or "\0" in passphrase:
        raise TunnelError("la passphrase no puede contener saltos de línea ni NUL")


def create_helper(base_dir: str | os.PathLike[str] | None = None) -> Path:
    """Crea un directorio 0700 con el helper 0700 y devuelve la ruta del script."""
    if base_dir is None:
        base_dir = os.environ.get("XDG_RUNTIME_DIR") or None
    directory = Path(tempfile.mkdtemp(prefix="tdb-askpass-", dir=base_dir))
    os.chmod(directory, 0o700)
    path = directory / HELPER_NAME
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(HELPER_SCRIPT)
    return path


def remove_helper(path: Path | None) -> None:
    if path is not None:
        shutil.rmtree(path.parent, ignore_errors=True)


def askpass_env(
    passphrase: str,
    helper_path: str | os.PathLike[str],
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    check_passphrase(passphrase)
    env = dict(os.environ if base_env is None else base_env)
    env["SSH_ASKPASS"] = os.fspath(helper_path)
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env.setdefault("DISPLAY", ":0")
    env[PASSPHRASE_VAR] = passphrase
    return env
