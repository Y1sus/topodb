# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de Risk, Action, Statement v3, Policy, Decision y StatementReport.
import itertools

import pytest
from tdb_contracts import (
    RULE_KEYS,
    Action,
    ContractError,
    Decision,
    Policy,
    Risk,
    ScriptDecision,
    Statement,
    StatementKind,
    StatementReport,
    stricter,
)


def fail(cls, data):
    with pytest.raises(ContractError) as exc:
        cls.from_dict(data)
    return exc.value


def test_action_order_is_total_and_strict():
    order = [Action.ALLOW, Action.CONFIRM, Action.CONFIRM_TYPING_NAME, Action.BLOCK]
    for (i, a), (j, b) in itertools.product(enumerate(order), repeat=2):
        assert (a < b) == (i < j)
        assert (a >= b) == (i >= j)
    assert [a.rank for a in order] == [0, 1, 2, 3]


def test_stricter():
    assert stricter() is Action.ALLOW
    assert stricter(Action.CONFIRM, Action.BLOCK, Action.ALLOW) is Action.BLOCK
    assert stricter(Action.CONFIRM, Action.CONFIRM_TYPING_NAME) is Action.CONFIRM_TYPING_NAME


def test_rule_keys_match_risks():
    assert set(RULE_KEYS) == {r.value for r in Risk}
    assert "unclassified" in RULE_KEYS


def test_statement_v3_round_trip_and_defaults():
    s = Statement.from_dict({"text": "DELETE FROM t"})
    assert (s.start, s.end, s.tables, s.risks) == (0, None, (), ())
    full = Statement.from_dict(
        {
            "text": "DELETE FROM t",
            "kind": "delete",
            "start": 10,
            "end": 23,
            "tables": ["t"],
            "risks": ["delete_without_where", "write"],
        }
    )
    assert full.risks == (Risk.DELETE_WITHOUT_WHERE, Risk.WRITE)
    assert Statement.from_dict(full.to_dict()) == full


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"start": -1}, "start"),
        ({"start": "0"}, "start"),
        ({"start": 5, "end": 4}, "end"),
        ({"end": True}, "end"),
        ({"tables": "t"}, "tables"),
        ({"tables": [""]}, "tables[0]"),
        ({"tables": ["a", 3]}, "tables[1]"),
        ({"risks": ["nope"]}, "risks[0]"),
        ({"risks": ["drop", "drop"]}, "risks[1]"),
        ({"risks": "drop"}, "risks"),
    ],
)
def test_statement_v3_invalid(changes, path):
    assert fail(Statement, {"text": "x", **changes}).path == path


def test_policy_round_trip_and_lookup():
    p = Policy.from_dict(
        {
            "name": "production",
            "read_only": False,
            "delete_without_where": "block",
            "ddl": "confirm_typing_name",
        }
    )
    assert p.action_for(Risk.DELETE_WITHOUT_WHERE) is Action.BLOCK
    assert p.action_for(Risk.DROP) is None
    assert Policy.from_dict(p.to_dict()) == p


def test_policy_empty_defaults():
    p = Policy.from_dict({"name": "local"})
    assert p.read_only is False and p.rules == ()


@pytest.mark.parametrize(
    ("data", "path"),
    [
        ({"name": "p", "delete_whitout_where": "block"}, "delete_whitout_where"),
        ({"name": "p", "drop": "bloquear"}, "drop"),
        ({"name": "p", "drop": None}, "drop"),
        ({"name": "p", "read_only": "si"}, "read_only"),
        ({"name": "P!"}, "name"),
        ({}, "name"),
        ({"name": "p", "password": "x"}, "password"),
        ({"name": "p", "schema_version": 2}, "schema_version"),
    ],
)
def test_policy_invalid_never_silently_ignores_keys(data, path):
    assert fail(Policy, data).path == path


def test_decision_confirm_text_rules():
    d = Decision.from_dict(
        {"action": "confirm_typing_name", "risks": ["ddl"], "confirm_text": "production"}
    )
    assert d.confirm_text == "production"
    assert Decision.from_dict(d.to_dict()) == d
    assert fail(Decision, {"action": "confirm_typing_name"}).path == "confirm_text"
    assert fail(Decision, {"action": "block", "confirm_text": "x"}).path == "confirm_text"
    assert fail(Decision, {"action": "bloquear"}).path == "action"
    assert fail(Decision, {"action": "allow", "risks": ["x"]}).path == "risks[0]"


def test_script_decision_requires_max_action():
    a = {"action": "allow"}
    b = {"action": "block", "risks": ["drop"], "reason": "drop"}
    ok = ScriptDecision.from_dict({"action": "block", "decisions": [a, b]})
    assert ScriptDecision.from_dict(ok.to_dict()) == ok
    assert fail(ScriptDecision, {"action": "allow", "decisions": [a, b]}).path == "action"
    assert fail(ScriptDecision, {"action": "allow", "decisions": [a, {"action": "x"}]}).path == (
        "decisions[1].action"
    )
    assert fail(ScriptDecision, {"action": "allow", "decisions": "x"}).path == "decisions"


def test_statement_report_round_trip():
    r = StatementReport.from_dict(
        {"statement": {"text": "SELECT 1"}, "elapsed": 0.25, "rows_affected": 3, "error": "boom"}
    )
    assert StatementReport.from_dict(r.to_dict()) == r
    assert StatementReport.from_dict({"statement": {"text": "x"}, "elapsed": 1}).elapsed == 1.0


@pytest.mark.parametrize(
    ("data", "path"),
    [
        ({"statement": {"text": ""}, "elapsed": 0}, "statement.text"),
        ({"statement": {"text": "x"}, "elapsed": -1}, "elapsed"),
        ({"statement": {"text": "x"}, "elapsed": float("nan")}, "elapsed"),
        ({"statement": {"text": "x"}, "elapsed": True}, "elapsed"),
        ({"statement": {"text": "x"}, "elapsed": 0, "rows_affected": -1}, "rows_affected"),
        ({"statement": {"text": "x"}, "elapsed": 0, "error": 5}, "error"),
        ({"elapsed": 0}, "statement"),
    ],
)
def test_statement_report_invalid(data, path):
    assert fail(StatementReport, data).path == path


def test_statement_kind_unchanged():
    assert {k.value for k in StatementKind} == {
        "select",
        "insert",
        "update",
        "delete",
        "ddl",
        "other",
    }


def test_multiline_text_is_valid_but_nul_is_not():
    sql = "SELECT *\r\nFROM t\n WHERE id = 1"
    s = Statement.from_dict({"text": sql})
    assert Statement.from_dict(s.to_dict()) == s
    assert fail(Statement, {"text": "SELECT 1\x00"}).path == "text"
    assert Decision.from_dict({"action": "allow", "reason": "a\nb"}).reason == "a\nb"
    r = StatementReport.from_dict({"statement": {"text": "x"}, "elapsed": 0, "error": "l1\nl2"})
    assert r.error == "l1\nl2"


def test_single_line_fields_still_reject_newlines():
    assert fail(Policy, {"name": "a\nb"}).path == "name"
