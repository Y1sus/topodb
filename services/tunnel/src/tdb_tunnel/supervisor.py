# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Supervisor: reabre un túnel caído con backoff exponencial y número máximo de intentos.
from __future__ import annotations

import time
from collections.abc import Callable, Iterator

from tdb_tunnel.backoff import backoff
from tdb_tunnel.base import Endpoint, TunnelHandle
from tdb_tunnel.errors import TunnelClosed, TunnelError
from tdb_tunnel.events import EventCallback, EventKind, TunnelEvent, TunnelState, emit


class Supervisor:
    def __init__(
        self,
        tunnel: TunnelHandle,
        *,
        max_attempts: int = 5,
        delays: Callable[[], Iterator[float]] = backoff,
        sleep: Callable[[float], None] = time.sleep,
        on_event: EventCallback | None = None,
    ) -> None:
        self._tunnel = tunnel
        self._max_attempts = max_attempts
        self._delays = delays
        self._sleep = sleep
        self._on_event = on_event

    def ensure_alive(self) -> Endpoint:
        """Devuelve el endpoint vigente; si el túnel cayó lo reabre o lanza TunnelError."""
        tunnel = self._tunnel
        if tunnel.is_alive():
            return tunnel.endpoint
        if tunnel.state is TunnelState.CLOSED:
            raise TunnelClosed("el túnel fue cerrado; no se reabre solo")
        delays = self._delays()
        last = ""
        for attempt in range(1, self._max_attempts + 1):
            delay = next(delays)
            emit(
                self._on_event,
                TunnelEvent(EventKind.RETRYING, tunnel.connection_id, last, attempt, delay),
            )
            self._sleep(delay)
            if tunnel.state is TunnelState.CLOSED:
                raise TunnelClosed("el túnel se cerró durante la reconexión")
            try:
                return tunnel.open()
            except TunnelError as exc:
                last = str(exc)
        message = f"reconexión agotada tras {self._max_attempts} intentos: {last}"
        emit(
            self._on_event,
            TunnelEvent(EventKind.FAILED, tunnel.connection_id, message, self._max_attempts),
        )
        raise TunnelError(message)

    def watch(
        self,
        stop: Callable[[], bool],
        interval: float = 2.0,
        *,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        """Bucle de vigilancia para un hilo de la TUI; termina con stop() o al agotar reintentos."""
        nap = sleep or self._sleep
        while not stop():
            self.ensure_alive()
            nap(interval)
