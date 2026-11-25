# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Fábrica: elige el túnel según Connection.tunnel.kind.
from __future__ import annotations

from typing import Any

from tdb_contracts import Connection, TunnelKind

from tdb_tunnel.base import TunnelHandle
from tdb_tunnel.errors import TunnelNotNeeded
from tdb_tunnel.relay import Socks5Tunnel
from tdb_tunnel.ssh_tunnel import SshTunnelProcess


def make_tunnel(conn: Connection, passphrase: str | None = None, **kwargs: Any) -> TunnelHandle:
    """kwargs van al constructor del túnel. `passphrase` es la de ssh o la contraseña del proxy."""
    kind = conn.tunnel.kind
    if kind is TunnelKind.SSH:
        return SshTunnelProcess(conn, passphrase, **kwargs)
    if kind is TunnelKind.PROXY:
        return Socks5Tunnel(conn, proxy_password=passphrase, **kwargs)
    raise TunnelNotNeeded(f"la conexión {conn.id} no usa túnel")
