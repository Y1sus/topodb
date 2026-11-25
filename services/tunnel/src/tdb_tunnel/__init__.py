# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio tunnel: túneles ssh -L y relay SOCKS5 con reconexión y eventos.
from tdb_tunnel.askpass import askpass_env
from tdb_tunnel.backoff import backoff
from tdb_tunnel.base import Endpoint, TunnelHandle
from tdb_tunnel.command import build_ssh_command
from tdb_tunnel.errors import TunnelClosed, TunnelError, TunnelNotNeeded
from tdb_tunnel.events import EventKind, TunnelEvent, TunnelState
from tdb_tunnel.factory import make_tunnel
from tdb_tunnel.relay import Socks5Tunnel
from tdb_tunnel.socks5 import (
    Socks5Error,
    parse_auth_reply,
    parse_socks5_reply,
    socks5_auth_request,
    socks5_connect_request,
    socks5_greeting,
)
from tdb_tunnel.ssh_tunnel import SshTunnelProcess
from tdb_tunnel.supervisor import Supervisor

__all__ = [
    "Endpoint",
    "EventKind",
    "Socks5Error",
    "Socks5Tunnel",
    "SshTunnelProcess",
    "Supervisor",
    "TunnelClosed",
    "TunnelError",
    "TunnelEvent",
    "TunnelHandle",
    "TunnelNotNeeded",
    "TunnelState",
    "askpass_env",
    "backoff",
    "build_ssh_command",
    "make_tunnel",
    "parse_auth_reply",
    "parse_socks5_reply",
    "socks5_auth_request",
    "socks5_connect_request",
    "socks5_greeting",
]
