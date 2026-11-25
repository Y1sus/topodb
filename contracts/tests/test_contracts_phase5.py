# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de HistoryEntry y de los contratos de esquema (instantánea y diff).
import pytest
from tdb_contracts import (
    Action,
    ChangeKind,
    ContractError,
    Engine,
    HistoryEntry,
    HistoryOutcome,
    Risk,
    SchemaChange,
    SchemaDiff,
    SchemaSnapshot,
    StatementKind,
    TableSchema,
)

BASE = {
    "ts": "2026-11-24T15:47:48Z",
    "connection_id": "prod-app",
    "environment": "production",
    "text": "DELETE FROM t\nWHERE id = 1",
}


def fail(cls, data):
    with pytest.raises(ContractError) as exc:
        cls.from_dict(data)
    return exc.value.path


def test_history_round_trip_minimal_and_full():
    h = HistoryEntry.from_dict(BASE)
    assert (h.kind, h.outcome, h.action, h.risks, h.confirmed, h.redacted) == (
        StatementKind.OTHER,
        HistoryOutcome.COMPLETED,
        Action.ALLOW,
        (),
        False,
        False,
    )
    full = HistoryEntry.from_dict(
        {
            **BASE,
            "ts": "2026-11-24T15:47:48.123456Z",
            "kind": "delete",
            "outcome": "blocked",
            "action": "block",
            "risks": ["delete_without_where", "write"],
            "tables": ["t"],
            "confirmed": True,
            "redacted": True,
            "rows_affected": 3,
            "elapsed": 0.25,
            "error": "boom\nlinea 2",
            "id": 17,
        }
    )
    assert full.risks == (Risk.DELETE_WITHOUT_WHERE, Risk.WRITE)
    assert HistoryEntry.from_dict(full.to_dict()) == full
    assert HistoryEntry.from_dict(h.to_dict()) == h


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"ts": "2026-11-24 15:47:48"}, "ts"),
        ({"ts": "2026-11-24T15:47:48+00:00"}, "ts"),
        ({"connection_id": "Prod App"}, "connection_id"),
        ({"environment": ""}, "environment"),
        ({"text": ""}, "text"),
        ({"text": "x\x00"}, "text"),
        ({"outcome": "perdido"}, "outcome"),
        ({"action": "denegar"}, "action"),
        ({"risks": ["nope"]}, "risks[0]"),
        ({"rows_affected": -1}, "rows_affected"),
        ({"elapsed": -0.1}, "elapsed"),
        ({"elapsed": float("nan")}, "elapsed"),
        ({"elapsed": True}, "elapsed"),
        ({"id": 0}, "id"),
        ({"confirmed": "si"}, "confirmed"),
        ({"password": "x"}, "password"),
        ({"extra": 1}, "extra"),
        ({"schema_version": 3}, "schema_version"),
    ],
)
def test_history_invalid(changes, path):
    assert fail(HistoryEntry, {**BASE, **changes}) == path


SNAP = {
    "engine": "mysql",
    "database": "ventas",
    "tables": [
        {
            "name": "clientes",
            "columns": [
                {"name": "id", "type_name": "int", "nullable": False, "extra": "auto_increment"},
                {"name": "email", "type_name": "varchar(120)", "default": "''"},
            ],
            "primary_key": ["id"],
            "indexes": [{"name": "uq_email", "columns": ["email"], "unique": True}],
            "foreign_keys": [
                {
                    "name": "fk_x",
                    "columns": ["id"],
                    "ref_table": "otra",
                    "ref_columns": ["id"],
                    "on_delete": "CASCADE",
                }
            ],
        }
    ],
}


def test_snapshot_round_trip():
    s = SchemaSnapshot.from_dict(SNAP)
    assert s.engine is Engine.MYSQL and s.tables[0].primary_key == ("id",)
    assert SchemaSnapshot.from_dict(s.to_dict()) == s
    assert SchemaSnapshot.from_dict({"engine": "postgresql", "database": "d"}).tables == ()


def mutate(path, value):
    import copy

    data = copy.deepcopy(SNAP)
    node = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return data


@pytest.mark.parametrize(
    ("path", "value", "where"),
    [
        (("engine",), "oracle", "engine"),
        (("database",), "", "database"),
        (("tables", 0, "name"), "", "tables[0].name"),
        (("tables", 0, "primary_key"), ["nope"], "tables[0].primary_key[0]"),
        (("tables", 0, "columns", 0, "nullable"), "no", "tables[0].columns[0].nullable"),
        (("tables", 0, "columns", 1, "name"), "id", "tables[0].columns[1]"),
        (("tables", 0, "indexes", 0, "columns"), [], "tables[0].indexes[0].columns"),
        (
            ("tables", 0, "foreign_keys", 0, "ref_columns"),
            ["a", "b"],
            "tables[0].foreign_keys[0].ref_columns",
        ),
        (("tables", 0, "indexes", 0, "extra"), 1, "tables[0].indexes[0].extra"),
        (("schema_version",), 3, "schema_version"),
    ],
)
def test_snapshot_invalid(path, value, where):
    assert fail(SchemaSnapshot, mutate(path, value)) == where


def test_table_names_must_be_unique():
    two = {**SNAP, "tables": [SNAP["tables"][0], SNAP["tables"][0]]}
    assert fail(SchemaSnapshot, two) == "tables[1]"


def test_diff_round_trip_and_invalid():
    d = SchemaDiff.from_dict(
        {
            "left": "develop",
            "right": "production",
            "engine": "mysql",
            "changes": [
                {
                    "kind": "column_changed",
                    "table": "t",
                    "name": "c",
                    "left": "int",
                    "right": "bigint",
                },
                {"kind": "table_only_left", "table": "u"},
            ],
        }
    )
    assert d.changes[0].kind is ChangeKind.COLUMN_CHANGED
    assert SchemaDiff.from_dict(d.to_dict()) == d
    assert fail(SchemaChange, {"kind": "otro", "table": "t"}) == "kind"
    assert (
        fail(SchemaDiff, {"left": "a", "right": "b", "engine": "mysql", "changes": "x"})
        == "changes"
    )
    assert TableSchema.from_dict({"name": "t", "columns": []}).columns == ()
