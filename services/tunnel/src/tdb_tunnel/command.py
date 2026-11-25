# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Construcción pura del comando ssh -L a partir de una Connection.
from __future__ import annotations

from tdb_contracts import Connection, TunnelKind

from tdb_tunnel.errors import TunnelError, TunnelNotNeeded
from tdb_tunnel.jumpconf import check_config_path, jump_aliases

LOCAL_ADDR = "127.0.0.1"


def _bracket(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


def build_ssh_command(
    conn: Connection,
    local_port: int,
    ssh_bin: str = "ssh",
    *,
    has_passphrase: bool = False,
    config_path: str | None = None,
) -> list[str]:
    """Argv de `ssh -N -L`; nunca incluye secretos. Sin passphrase fuerza BatchMode.

    Con `jump` hace falta `config_path` (ver `jumpconf`): los saltos se resuelven por alias
    en ese ssh_config para que `-i` y `accept-new` también se apliquen a ellos.
    """
    kind = conn.tunnel.kind
    if kind is TunnelKind.NONE:
        raise TunnelNotNeeded(f"la conexión {conn.id} no usa túnel")
    if kind is TunnelKind.PROXY or conn.tunnel.ssh is None:
        raise TunnelError("kind=proxy no usa ssh: usa Socks5Tunnel")
    if not 1 <= local_port <= 65535:
        raise ValueError(f"puerto local fuera de rango: {local_port}")

    ssh = conn.tunnel.ssh
    aliases = jump_aliases(conn)
    if aliases and config_path is None:
        raise TunnelError("jump requiere config_path (ssh_config temporal de saltos)")
    if aliases:
        check_config_path(str(config_path))
    argv = [
        ssh_bin,
        "-N",
        "-L",
        f"{LOCAL_ADDR}:{local_port}:{_bracket(conn.host)}:{conn.port}",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-o",
        "ServerAliveCountMax=3",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    if not has_passphrase:
        argv += ["-o", "BatchMode=yes"]
    if ssh.port != 22:
        argv += ["-p", str(ssh.port)]
    if ssh.identity_file:
        argv += ["-i", ssh.identity_file]
    if aliases:
        argv += ["-F", str(config_path), "-J", ",".join(aliases)]
    if ssh.user:
        argv += ["-l", ssh.user]
    argv += ["--", ssh.host]
    return argv
