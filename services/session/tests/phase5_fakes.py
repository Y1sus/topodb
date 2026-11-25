# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de la Fase 5: driver con páginas y snapshot, recorder falso y llavero con borrado.
# ruff: noqa: S105, S106
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from remember_fakes import WritableStore
from session_fakes import COLS, FakeCursor, FakeDriver, Rig
from tdb_contracts import Column, Engine, HistoryEntry, SchemaSnapshot, SecretRef
from tdb_secrets import SecretsUnavailable

SNAPSHOT = SchemaSnapshot(engine=Engine.MYSQL, database="app")


class HookCursor(FakeCursor):
    def __init__(self, base: FakeCursor, hook: Callable[[int], None] | None) -> None:
        super().__init__(base.columns, base._rows, base.rowcount, base.elapsed)
        self.hook = hook
        self.pages = 0

    def fetch(self, n: int | None = None):
        self.pages += 1
        if self.hook is not None:
            self.hook(self.pages)
        return super().fetch(n)


class Fake5Driver(FakeDriver):
    def __init__(
        self,
        *,
        n_rows: int = 5,
        fetch_hook: Callable[[int], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.n_rows = n_rows
        self.fetch_hook = fetch_hook
        self.snapshot_calls: list[str | None] = []
        self.snapshot_error: Exception | None = None
        self.cursors: list[HookCursor] = []

    def execute(self, stmt: Any, *, params: Any = None, fetch_size: int = 1000):
        cur = super().execute(stmt, params=params, fetch_size=fetch_size)
        if not cur.columns:
            return cur
        rows = [(i, f"v{i}") for i in range(self.n_rows)]
        hooked = HookCursor(
            FakeCursor((Column("n", "int"), Column("s", "text")), rows, -1, cur.elapsed),
            self.fetch_hook,
        )
        self._active = hooked
        self.cursors.append(hooked)
        return hooked

    def schema_snapshot(self, database: str | None = None) -> SchemaSnapshot:
        self._check()
        self.snapshot_calls.append(database)
        self.calls.append(f"snapshot:{database}")
        if self.snapshot_error is not None:
            raise self.snapshot_error
        return SNAPSHOT


class Rig5(Rig):
    def driver_factory(self, conn, password, endpoint, **kwargs: Any) -> Fake5Driver:
        self.order.append("driver.open")
        self.driver_calls.append({"password": password, "endpoint": endpoint, **kwargs})
        if self.driver_fail:
            raise self.driver_fail.pop(0)
        driver = Fake5Driver(**self.driver_kwargs)
        driver.read_only = kwargs.get("read_only", False)
        self.drivers.append(driver)
        return driver


class Recorder:
    def __init__(self, raises: Exception | None = None) -> None:
        self.entries: list[HistoryEntry] = []
        self.raises = raises
        self.calls = 0

    def __call__(self, entry: HistoryEntry) -> None:
        self.calls += 1
        if self.raises is not None:
            raise self.raises
        self.entries.append(entry)

    def outcomes(self) -> list[str]:
        return [e.outcome.value for e in self.entries]

    def texts(self) -> list[str]:
        return [e.text for e in self.entries]


class DeletingStore(WritableStore):
    def __init__(self, *args: Any, delete_error: Exception | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.delete_error = delete_error
        self.deleted: list[str] = []

    def delete(self, ref: SecretRef) -> None:
        if self.unavailable:
            raise SecretsUnavailable("no hay keyring utilizable en este sistema")
        if self.delete_error is not None:
            raise self.delete_error
        self.deleted.append(ref.ref)
        self.values.pop(ref.ref, None)


__all__ = ["COLS", "SNAPSHOT", "DeletingStore", "Fake5Driver", "Rig5", "Recorder"]
