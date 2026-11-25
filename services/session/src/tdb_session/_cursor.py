# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ResultCursor de la sesión: envuelve el Cursor del driver y falla claro si la sesión murió.
from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from tdb_contracts import Column, QueryResult
from tdb_driver import ConnectionLost

from tdb_session.api import SessionError


class SessionCursor:
    def __init__(
        self, inner: Any, gate: Callable[[], None], on_lost: Callable[[str], None]
    ) -> None:
        self._inner = inner
        self._gate = gate
        self._on_lost = on_lost
        self._closed = False

    @property
    def columns(self) -> tuple[Column, ...]:
        return tuple(self._inner.columns)

    @property
    def rowcount(self) -> int | None:
        return self._inner.rowcount

    @property
    def elapsed(self) -> float:
        return self._inner.elapsed

    @property
    def closed(self) -> bool:
        if self._closed or bool(self._inner.closed):
            return True
        try:
            self._gate()
        except SessionError:
            return True
        return False

    def fetch(self, n: int | None = None) -> QueryResult:
        self._gate()
        try:
            return self._inner.fetch(n)
        except ConnectionLost as exc:
            self._on_lost(str(exc))
            raise

    def close(self) -> None:
        self._closed = True
        with contextlib.suppress(Exception):
            self._inner.close()
