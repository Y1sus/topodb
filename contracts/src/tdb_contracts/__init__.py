# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contratos compartidos entre servicios de tdb (esquema versionado).
from tdb_contracts._validate import FORBIDDEN_KEYS
from tdb_contracts.connection import (
    Connection,
    Engine,
    JumpHop,
    ProxySpec,
    SecretRef,
    SshTunnel,
    Tls,
    TlsMode,
    Tunnel,
    TunnelKind,
    connections_from_list,
    parse_jump,
)
from tdb_contracts.dbschema import (
    ChangeKind,
    ColumnSchema,
    ForeignKeySchema,
    IndexSchema,
    SchemaChange,
    SchemaDiff,
    SchemaSnapshot,
    TableSchema,
)
from tdb_contracts.decision import Decision, ScriptDecision
from tdb_contracts.edits import MAX_CHANGES, ChangeSet, EditKind, RowChange, Value
from tdb_contracts.environment import Environment
from tdb_contracts.errors import ContractError
from tdb_contracts.history import HistoryEntry, HistoryOutcome
from tdb_contracts.policy import RULE_KEYS, Policy
from tdb_contracts.report import MAX_WARNING_LEN, MAX_WARNINGS, StatementReport, clean_warnings
from tdb_contracts.result import Column, QueryResult
from tdb_contracts.risk import Action, Risk, stricter
from tdb_contracts.server_text import ArrayText, JsonText, ServerText
from tdb_contracts.statement import Statement, StatementKind
from tdb_contracts.version import SCHEMA_VERSION

__all__ = [
    "ArrayText",
    "JsonText",
    "ServerText",
    "TableSchema",
    "SchemaSnapshot",
    "SchemaDiff",
    "SchemaChange",
    "IndexSchema",
    "HistoryOutcome",
    "HistoryEntry",
    "ForeignKeySchema",
    "ColumnSchema",
    "ChangeKind",
    "ChangeSet",
    "EditKind",
    "MAX_CHANGES",
    "RowChange",
    "Tls",
    "TlsMode",
    "Value",
    "FORBIDDEN_KEYS",
    "RULE_KEYS",
    "SCHEMA_VERSION",
    "Action",
    "Column",
    "Connection",
    "ContractError",
    "Decision",
    "Engine",
    "Environment",
    "JumpHop",
    "Policy",
    "ProxySpec",
    "QueryResult",
    "Risk",
    "ScriptDecision",
    "SecretRef",
    "SshTunnel",
    "Statement",
    "StatementKind",
    "MAX_WARNINGS",
    "MAX_WARNING_LEN",
    "StatementReport",
    "clean_warnings",
    "Tunnel",
    "TunnelKind",
    "connections_from_list",
    "parse_jump",
    "stricter",
]
