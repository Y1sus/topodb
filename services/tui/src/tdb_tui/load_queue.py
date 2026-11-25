# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Cola de cargas de metadatos: una a la vez por conexión; SessionBusy se reintenta, no es un fallo.
from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from typing import Any

from tdb_session.api import SessionBusy

Spawn = Callable[[Callable[[], Any], Callable[[Any], None], Callable[[BaseException], None]], None]
Later = Callable[[float, Callable[[], None]], Any]


@dataclass
class _Job:
    key: Hashable
    fn: Callable[[], Any]
    ok: Callable[[Any], None]
    err: Callable[[BaseException], None]
    attempts: int = 0


@dataclass
class _Lane:
    queue: deque[_Job] = field(default_factory=deque)
    pending: set[Hashable] = field(default_factory=set)
    inflight: bool = False
    cooling: bool = False
    generation: int = 0
    idle: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.idle.set()


class LoadQueue:
    """Serializa las cargas de una conexión: la sesión rechaza lo concurrente con `SessionBusy`.

    Un `SessionBusy` espera `retry_delay` y reintenta la misma carga (hasta `max_retries`); solo
    entonces se informa como error. `invalidate` descarta lo pendiente y los resultados en vuelo.
    """

    def __init__(
        self,
        spawn: Spawn,
        later: Later,
        *,
        retry_delay: float = 0.15,
        max_retries: int = 40,
    ) -> None:
        self._spawn = spawn
        self._later = later
        self.retry_delay = retry_delay
        self.max_retries = max_retries
        self._lanes: dict[str, _Lane] = {}
        self.retries = 0
        self.spawned = 0

    def _lane(self, conn_id: str) -> _Lane:
        return self._lanes.setdefault(conn_id, _Lane())

    def submit(
        self,
        conn_id: str,
        key: Hashable,
        fn: Callable[[], Any],
        ok: Callable[[Any], None],
        err: Callable[[BaseException], None],
    ) -> bool:
        """Encola la carga; `False` si ya había otra con la misma clave pendiente."""
        lane = self._lane(conn_id)
        if key in lane.pending:
            return False
        lane.pending.add(key)
        lane.queue.append(_Job(key, fn, ok, err))
        lane.idle.clear()
        self._pump(conn_id)
        return True

    def is_pending(self, conn_id: str, key: Hashable) -> bool:
        return key in self._lane(conn_id).pending

    def idle(self, conn_id: str) -> bool:
        return self._lane(conn_id).idle.is_set()

    def busy(self) -> list[str]:
        """Conexiones con cargas en vuelo o pendientes (para la barra de actividad)."""
        return sorted(cid for cid, lane in self._lanes.items() if not lane.idle.is_set())

    def wait_idle(self, conn_id: str, timeout: float) -> bool:
        """Bloquea (desde un worker) hasta que la conexión no tenga cargas; con tope."""
        return self._lane(conn_id).idle.wait(timeout)

    def invalidate(self, conn_id: str | None = None) -> None:
        for cid in [conn_id] if conn_id is not None else list(self._lanes):
            lane = self._lane(cid)
            lane.generation += 1
            lane.queue.clear()
            lane.pending.clear()
            lane.inflight = False
            lane.cooling = False
            lane.idle.set()

    def _settle(self, lane: _Lane) -> None:
        if not lane.queue and not lane.inflight and not lane.cooling:
            lane.idle.set()

    def _pump(self, conn_id: str) -> None:
        lane = self._lane(conn_id)
        if lane.inflight or lane.cooling or not lane.queue:
            return
        job = lane.queue.popleft()
        lane.inflight = True
        gen = lane.generation
        self.spawned += 1

        def ok(value: Any) -> None:
            if gen != lane.generation:
                return
            lane.inflight = False
            lane.pending.discard(job.key)
            try:
                job.ok(value)
            finally:
                self._settle(lane)
                self._pump(conn_id)

        def err(exc: BaseException) -> None:
            if gen != lane.generation:
                return
            lane.inflight = False
            if isinstance(exc, SessionBusy) and job.attempts < self.max_retries:
                job.attempts += 1
                self.retries += 1
                lane.queue.appendleft(job)
                lane.cooling = True
                self._later(self.retry_delay, lambda: self._wake(conn_id, gen))
                return
            lane.pending.discard(job.key)
            try:
                job.err(exc)
            finally:
                self._settle(lane)
                self._pump(conn_id)

        self._spawn(job.fn, ok, err)

    def _wake(self, conn_id: str, gen: int) -> None:
        lane = self._lane(conn_id)
        if gen != lane.generation:
            return
        lane.cooling = False
        self._pump(conn_id)
        self._settle(lane)
