# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ssh_config temporal por salto: -i y accept-new no llegan a los saltos de -J por línea de comandos.
from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from tdb_contracts import Connection, TunnelKind

from tdb_tunnel.errors import TunnelError

ALIAS_PREFIX = "tdb-j"
CONFIG_NAME = "ssh_config"
USER_CONFIGS = ("~/.ssh/config", "/etc/ssh/ssh_config")
CONFIG_ENV = "TDB_SSH_CONFIG"
_FORBIDDEN_KEY_CHARS = frozenset('"\\')


def jump_aliases(conn: Connection) -> list[str]:
    """Alias `tdb-j<N>` de cada salto, en el orden de `jump`; vacío sin salto."""
    ssh = conn.tunnel.ssh
    if conn.tunnel.kind is not TunnelKind.SSH or ssh is None:
        return []
    return [f"{ALIAS_PREFIX}{i}" for i, _ in enumerate(ssh.jump_hops)]


def _quote(path: str, what: str) -> str:
    if any(c in _FORBIDDEN_KEY_CHARS or ord(c) < 32 or ord(c) == 127 for c in path):
        raise TunnelError(
            f"{what} con comillas, barra invertida o control no es compatible con jump"
        )
    return '"' + path.replace("%", "%%") + '"'


_SAFE_PATH = re.compile(r"[A-Za-z0-9_./-]+")


def check_config_path(path: str) -> str:
    """ssh pasa `-F <ruta>` sin comillas por `$SHELL -c` a cada salto: solo caracteres inertes."""
    if not _SAFE_PATH.fullmatch(path):
        raise TunnelError("la ruta del ssh_config temporal tiene caracteres no seguros para ssh")
    return path


def user_configs(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Configuración de ssh que se incluye tras los saltos: `TDB_SSH_CONFIG` o la estándar."""
    custom = (os.environ if env is None else env).get(CONFIG_ENV)
    return (custom,) if custom else USER_CONFIGS


def build_jump_config(
    conn: Connection,
    *,
    has_passphrase: bool = False,
    includes: Sequence[str] | None = None,
) -> str:
    """Texto del ssh_config: un bloque por salto y luego la configuración normal del usuario.

    Primer valor gana en ssh_config: los bloques de tdb van antes y solo aplican a sus alias.
    `Match all` cierra el último `Host` para que los `Include` finales sean globales.
    """
    ssh = conn.tunnel.ssh
    if ssh is None:
        raise TunnelError("la conexión no tiene bloque ssh")
    lines = ["# tdb: generado, se borra al cerrar el túnel"]
    for alias, hop in zip(jump_aliases(conn), ssh.jump_hops, strict=True):
        lines += [f"Host {alias}", f"  HostName {hop.host}", f"  Port {hop.port}"]
        if hop.user:
            lines.append(f"  User {hop.user}")
        if ssh.identity_file:
            lines.append(f"  IdentityFile {_quote(ssh.identity_file, 'identity_file')}")
        lines += [
            "  StrictHostKeyChecking accept-new",
            "  ServerAliveInterval 30",
            "  ServerAliveCountMax 3",
        ]
        if not has_passphrase:
            lines.append("  BatchMode yes")
    lines.append("Match all")
    chosen = USER_CONFIGS if includes is None else includes
    lines += [
        f"Include {p}" if p in USER_CONFIGS else f"Include {_quote(p, CONFIG_ENV)}" for p in chosen
    ]
    return "\n".join(lines) + "\n"


def write_config(text: str, base_dir: str | os.PathLike[str] | None = None) -> Path:
    """Escribe el ssh_config en un directorio 0700 (archivo 0600) y devuelve su ruta."""
    if base_dir is None:
        base_dir = os.environ.get("XDG_RUNTIME_DIR") or None
    directory = Path(tempfile.mkdtemp(prefix="tdb-jump-", dir=base_dir))
    os.chmod(directory, 0o700)
    path = directory / CONFIG_NAME
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def remove_config(path: Path | None) -> None:
    if path is not None:
        shutil.rmtree(path.parent, ignore_errors=True)
