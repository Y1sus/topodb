# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Búsqueda de puerto local libre y detección de "puerto ocupado" en stderr de ssh.
from __future__ import annotations

import re
import socket

BUSY_RE = re.compile(
    r"address already in use|could not request local forwarding|cannot listen to port|"
    r"bind\b.*(in use|permission denied)",
    re.IGNORECASE,
)


def find_free_port() -> int:
    """Enlaza 127.0.0.1:0 y lo libera. Hay carrera: otro proceso puede tomarlo antes que ssh."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def port_busy(stderr: str) -> bool:
    return bool(BUSY_RE.search(stderr))


def tcp_probe(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False
