# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de Environment, Statement y QueryResult.
import pytest
from tdb_contracts import (
    ContractError,
    Environment,
    QueryResult,
    Statement,
    StatementKind,
)


def fail(cls, data):
    with pytest.raises(ContractError) as exc:
        cls.from_dict(data)
    return exc.value.path


def test_environment_round_trip():
    e = Environment.from_dict({"name": "production", "color": "red", "policy": "production"})
    assert Environment.from_dict(e.to_dict()) == e
    assert (
        Environment.from_dict({"name": "x", "color": "#ff0000", "policy": "x"}).color == "#ff0000"
    )


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"name": "Prod"}, "name"),
        ({"color": "#ff00"}, "color"),
        ({"color": ""}, "color"),
        ({"policy": "con espacio"}, "policy"),
        ({"x": 1}, "x"),
        ({"schema_version": 9}, "schema_version"),
    ],
)
def test_environment_invalid(changes, path):
    data = {"name": "prod", "color": "red", "policy": "prod", **changes}
    assert fail(Environment, data) == path


def test_environment_requires_fields():
    assert fail(Environment, {"name": "prod", "color": "red"}) == "policy"


def test_statement_round_trip_and_default():
    s = Statement.from_dict({"text": "SELECT 1"})
    assert s.kind is StatementKind.OTHER
    s2 = Statement.from_dict({"text": "DELETE FROM t", "kind": "delete"})
    assert Statement.from_dict(s2.to_dict()) == s2


@pytest.mark.parametrize(
    ("data", "path"),
    [
        ({"text": ""}, "text"),
        ({"text": "   \n"}, "text"),
        ({"text": 1}, "text"),
        ({"text": "x", "kind": "merge"}, "kind"),
        ({}, "text"),
    ],
)
def test_statement_invalid(data, path):
    assert fail(Statement, data) == path


def test_result_round_trip():
    data = {
        "columns": [{"name": "id", "type_name": "int"}, {"name": "n", "type_name": "text"}],
        "rows": [[1, "a"], [2, None]],
        "cursor": "c1",
        "has_more": True,
    }
    r = QueryResult.from_dict(data)
    assert r.rows == ((1, "a"), (2, None))
    assert QueryResult.from_dict(r.to_dict()) == r


def test_result_defaults_empty():
    r = QueryResult.from_dict({"columns": []})
    assert r.rows == () and r.cursor is None and r.has_more is False


@pytest.mark.parametrize(
    ("data", "path"),
    [
        ({"columns": "x"}, "columns"),
        ({"columns": [{"name": "a"}]}, "columns[0].type_name"),
        ({"columns": [{"name": "a", "type_name": "t"}], "rows": [[1, 2]]}, "rows[0]"),
        ({"columns": [{"name": "a", "type_name": "t"}], "rows": [5]}, "rows[0]"),
        ({"columns": [{"name": "a", "type_name": "t"}], "rows": "x"}, "rows"),
        ({"columns": [], "has_more": True}, "cursor"),
        ({"columns": [], "has_more": "si"}, "has_more"),
        ({"columns": [], "cursor": 3}, "cursor"),
    ],
)
def test_result_invalid(data, path):
    assert fail(QueryResult, data) == path
