# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Dobles de la Fase 7.3: driver con table_info/table_ddl y armador de sesiones por motor.
from __future__ import annotations

from dataclasses import replace
from typing import Any

from phase5_fakes import Fake5Driver, Rig5
from session_fakes import ENV, connection
from tdb_contracts import ColumnSchema
from tdb_driver import TableDetail

DETAIL = TableDetail("orders", (ColumnSchema("id", "bigint", False),), ("id",))


class FakeTableDriver(Fake5Driver):
    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.info_calls: list[tuple[str, str | None]] = []
        self.ddl_calls: list[tuple[str, str | None]] = []
        self.table_error: Exception | None = None

    def table_info(self, table: str, database: str | None = None) -> TableDetail:
        self._check()
        self.info_calls.append((table, database))
        if self.table_error is not None:
            raise self.table_error
        return DETAIL

    def table_ddl(self, table: str, database: str | None = None) -> str:
        self._check()
        self.ddl_calls.append((table, database))
        if self.table_error is not None:
            raise self.table_error
        return f"CREATE TABLE {table}"


class RigT(Rig5):
    def __init__(self, engine: str = "mysql", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.engine = engine

    def driver_factory(self, conn, password, endpoint, **kwargs: Any) -> FakeTableDriver:
        self.order.append("driver.open")
        driver = FakeTableDriver(**self.driver_kwargs)
        driver.read_only = kwargs.get("read_only", False)
        self.drivers.append(driver)
        return driver

    def open(self, *args: Any, **kwargs: Any):
        if not args and "conn" not in kwargs:
            kwargs["conn"] = replace(connection(engine=self.engine), environment=ENV.name)
        return super().open(*args, **kwargs)
