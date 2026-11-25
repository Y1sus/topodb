# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Descripción serializable de la forma de los contratos, para detectar cambios sin versión.
from __future__ import annotations

import dataclasses
from enum import Enum
from typing import Any

from tdb_contracts import (
    connection,
    dbschema,
    decision,
    edits,
    environment,
    history,
    policy,
    report,
    result,
    risk,
    statement,
)
from tdb_contracts.version import SCHEMA_VERSION

_DATACLASSES = (
    connection.SecretRef,
    connection.SshTunnel,
    connection.Tls,
    connection.ProxySpec,
    connection.Tunnel,
    connection.Connection,
    environment.Environment,
    statement.Statement,
    result.Column,
    result.QueryResult,
    policy.Policy,
    decision.Decision,
    decision.ScriptDecision,
    report.StatementReport,
    history.HistoryEntry,
    dbschema.ColumnSchema,
    dbschema.IndexSchema,
    dbschema.ForeignKeySchema,
    dbschema.TableSchema,
    dbschema.SchemaSnapshot,
    dbschema.SchemaChange,
    dbschema.SchemaDiff,
    edits.RowChange,
    edits.ChangeSet,
)
_ENUMS = (
    connection.Engine,
    connection.TlsMode,
    connection.TunnelKind,
    statement.StatementKind,
    risk.Risk,
    risk.Action,
    history.HistoryOutcome,
    dbschema.ChangeKind,
    edits.EditKind,
)


def describe() -> dict[str, Any]:
    contracts = {
        cls.__name__: {f.name: str(f.type) for f in dataclasses.fields(cls)} for cls in _DATACLASSES
    }
    enums: dict[str, list[str]] = {
        cls.__name__: [m.value for m in cls] for cls in _ENUMS if issubclass(cls, Enum)
    }
    return {"schema_version": SCHEMA_VERSION, "contracts": contracts, "enums": enums}
