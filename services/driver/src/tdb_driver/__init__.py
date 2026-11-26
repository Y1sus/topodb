# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servicio driver de tdb: acceso a MySQL, MariaDB, PostgreSQL y MongoDB con cursores del servidor.
from tdb_driver.base import Driver
from tdb_driver.cursor import Cursor, DatabaseSwitch
from tdb_driver.edits import PREVIEW_VALUE_LEN, render_changes
from tdb_driver.errors import (
    CancelFailed,
    ConnectError,
    ConnectionLost,
    CursorClosed,
    DriverClosed,
    DriverError,
    EditError,
    InvalidDatabaseName,
    QueryCancelled,
    QueryError,
    StatementRejected,
)
from tdb_driver.factory import open_driver
from tdb_driver.filters import MAX_FILTER_VALUES, is_mongo_document, render_filter
from tdb_driver.identifiers import (
    check_table_name,
    quote_mongo,
    quote_mysql,
    quote_pg,
)
from tdb_driver.mongo_driver import MongoDriver
from tdb_driver.mongo_script import parse_script as parse_mongo_plan
from tdb_driver.schema import TableDetail
from tdb_driver.values import to_stable

__all__ = [
    "CancelFailed",
    "ConnectError",
    "ConnectionLost",
    "Cursor",
    "CursorClosed",
    "DatabaseSwitch",
    "Driver",
    "DriverClosed",
    "DriverError",
    "EditError",
    "InvalidDatabaseName",
    "MAX_FILTER_VALUES",
    "MongoDriver",
    "PREVIEW_VALUE_LEN",
    "QueryCancelled",
    "QueryError",
    "StatementRejected",
    "TableDetail",
    "check_table_name",
    "is_mongo_document",
    "open_driver",
    "parse_mongo_plan",
    "quote_mongo",
    "quote_mysql",
    "quote_pg",
    "render_changes",
    "render_filter",
    "to_stable",
]
