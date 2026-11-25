# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Interfaz común (Protocol) de los túneles ssh y proxy.
from __future__ import annotations

from typing import Protocol, Self

from tdb_tunnel.events import TunnelState

Endpoint = tuple[str, int]


class TunnelHandle(Protocol):
    @property
    def connection_id(self) -> str: ...

    @property
    def state(self) -> TunnelState: ...

    @property
    def endpoint(self) -> Endpoint: ...

    def open(self) -> Endpoint: ...

    def is_alive(self) -> bool: ...

    def close(self) -> None: ...

    def __enter__(self) -> Self: ...

    def __exit__(self, *exc: object) -> None: ...
