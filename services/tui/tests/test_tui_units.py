# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Unidades puras: export, clipboard (con y sin TMUX), keymap, modelo y flujo.
import subprocess

import pytest
from tdb_contracts import Action, Decision, ScriptDecision, Statement
from tdb_session.api import Confirmation, RunPlan, Scope
from tdb_tui import files, model
from tdb_tui.clipboard import TMUX_ARGV, Clipboard
from tdb_tui.flow import GateKind, accepts, classify, confirmation_for
from tdb_tui.keymap import KEYMAP, make_bindings
from tdb_tui.model import (
    MAX_CELL,
    display,
    env_color,
    is_production,
    select_100,
    sort_key,
    visible_text,
)


def plan(action, text=None, n=1, reason="r"):
    stmts = tuple(Statement(f"select {i};") for i in range(n))
    decs = tuple(Decision(action, (), reason, text) for _ in stmts)
    return RunPlan(7, "x", Scope.ALL, stmts, ScriptDecision(action, decs))


# ------------------------------------------------------------------ archivos


def test_unique_path_no_pisa_lo_existente(tmp_path):
    (tmp_path / "r.csv").write_text("a")
    assert files.unique_path(tmp_path, "r", "csv").name == "r-1.csv"
    assert files.unique_path(tmp_path, "otro", "csv").name == "otro.csv"


def test_write_text_unique_no_sobrescribe_y_es_0600(tmp_path):
    p1 = files.write_text_unique(tmp_path, "r", "txt", "uno")
    p2 = files.write_text_unique(tmp_path, "r", "txt", "dos")
    assert (p1.name, p2.name) == ("r.txt", "r-1.txt")
    assert p1.read_text() == "uno" and p2.read_text() == "dos"
    assert oct(p1.stat().st_mode & 0o777) == "0o600"
    assert [f.name for f in tmp_path.iterdir() if f.name.startswith(".tdb")] == []


def test_write_text_unique_no_sigue_symlink_hacia_afuera(tmp_path):
    victim = tmp_path / "victima.txt"
    victim.write_text("original")
    d = tmp_path / "out"
    d.mkdir()
    (d / "r.txt").symlink_to(victim)
    p = files.write_text_unique(d, "r", "txt", "nuevo")
    assert victim.read_text() == "original" and p.name == "r-1.txt"


@pytest.mark.parametrize(
    ("raw", "esperado"),
    [("Prod PG", "Prod-PG"), ("../x", "x"), ("", "resultado"), ("a/b", "a-b"), ("ñandú", "and")],
)
def test_slug_deja_nombres_seguros(raw, esperado):
    assert files.slug(raw) == esperado


def test_default_name_usa_conexion_y_fecha():
    from datetime import datetime

    assert files.default_name("prod-my", "json", datetime(2026, 1, 2, 3, 4, 5)) == (
        "prod-my-20260102-030405.json"
    )


def test_cell_text_para_portapapeles():
    from datetime import date

    assert model.cell_text(None) == ""
    assert model.cell_text(b"\x01\xff") == "01ff"
    assert model.cell_text(date(2024, 1, 2)) == "2024-01-02"
    assert model.cell_text(7) == "7"


# -------------------------------------------------------------- clipboard


class Runner:
    def __init__(self, rc=0, exc=None):
        self.calls, self.rc, self.exc = [], rc, exc

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(argv, self.rc, b"", b"")


def test_tmux_usa_load_buffer_sin_shell_y_por_stdin():
    r, osc = Runner(), []
    res = Clipboard(env={"TMUX": "tmux-socket,1,0"}, runner=r).copy("hola; rm -rf /", osc.append)
    argv, kw = r.calls[0]
    assert argv == ["tmux", "load-buffer", "-w", "-"] == list(TMUX_ARGV)
    assert kw["input"] == b"hola; rm -rf /"
    assert kw["shell"] is False and kw["timeout"] > 0
    assert res.ok and res.method == "tmux" and osc == []


def test_sin_tmux_usa_osc52_y_no_lanza_subprocess():
    r, osc = Runner(), []
    res = Clipboard(env={}, runner=r).copy("x", osc.append)
    assert r.calls == [] and osc == ["x"] and res.method == "osc52" and res.ok


@pytest.mark.parametrize(
    "failure",
    [
        Runner(rc=1),
        Runner(exc=FileNotFoundError()),
        Runner(exc=subprocess.TimeoutExpired("tmux", 2)),
    ],
)
def test_tmux_falla_cae_a_osc52_con_aviso(failure):
    osc = []
    res = Clipboard(env={"TMUX": "1"}, runner=failure).copy("x", osc.append)
    assert osc == ["x"] and res.ok and res.detail and res.method == "osc52"


def test_osc52_que_falla_reporta_error():
    def boom(_):
        raise RuntimeError("sin driver")

    res = Clipboard(env={}, runner=Runner()).copy("x", boom)
    assert not res.ok and "OSC 52" in res.detail


# ----------------------------------------------------------------- keymap


def test_keymap_es_tabla_y_genera_bindings():
    assert set(KEYMAP["execute"]) >= {"ctrl+enter", "f5", "ctrl+e", "super+enter"}
    assert KEYMAP["execute_all"] == ("f6",)
    b = {x.id: x for x in make_bindings(["execute", "cancel_run"])}
    assert b["execute"].key == "ctrl+enter,f5,ctrl+e,super+enter" and b["execute"].priority
    assert b["cancel_run"].key == "escape"


# ------------------------------------------------------------------ modelo


def test_modelo_color_produccion_formato_y_orden():
    from tdb_contracts import Environment, Policy

    prod = Environment("production", "#ff0000", "strict")
    assert is_production(prod, None)
    assert is_production(Environment("x", "#00ff00", "p"), Policy("p", read_only=True))
    assert not is_production(Environment("local", "#00aa00", "open"), Policy("open"))
    assert env_color(Environment("x", "nocolorname", "p"), None) == "#888888"
    assert display(None) == "NULL" and display("a\nb") == "a\nb"
    assert len(visible_text(display("x" * 999), "", limit=MAX_CELL).plain) == 200
    assert sorted([None, "b", 2, 1.5, b"x", True], key=sort_key)[-1] is None


def test_select_100_cita_identificadores():
    from tdb_contracts import Connection

    my = Connection.from_dict(
        {
            "id": "a",
            "name": "A",
            "engine": "mysql",
            "host": "h",
            "port": 1,
            "user": "u",
            "environment": "e",
        }
    )
    pg = Connection.from_dict(
        {
            "id": "a",
            "name": "A",
            "engine": "postgresql",
            "host": "h",
            "port": 1,
            "user": "u",
            "environment": "e",
        }
    )
    assert select_100(my, "t`x", "db") == "SELECT * FROM `db`.`t``x` LIMIT 100;\n"
    assert select_100(pg, 'ta"b', "public") == 'SELECT * FROM "public"."ta""b" LIMIT 100;\n'


# -------------------------------------------------------------------- flujo


def test_classify_falla_cerrado():
    assert classify(plan(Action.ALLOW)).kind is GateKind.ALLOW
    assert classify(plan(Action.CONFIRM)).kind is GateKind.CONFIRM
    assert classify(plan(Action.BLOCK)).kind is GateKind.BLOCK
    assert classify(plan(Action.CONFIRM_TYPING_NAME, "db")).kind is GateKind.TYPING
    assert classify(plan(Action.ALLOW, n=0)).kind is GateKind.EMPTY
    # ALLOW con texto de confirmación, o TYPING sin texto: inconsistente -> bloqueo
    bad = RunPlan(
        1,
        "x",
        Scope.ALL,
        (Statement("select 1;"),),
        ScriptDecision(Action.ALLOW, (Decision(Action.CONFIRM_TYPING_NAME, (), "", "x"),)),
    )
    assert classify(bad).kind is GateKind.BLOCK
    notxt = RunPlan(
        1,
        "x",
        Scope.ALL,
        (Statement("select 1;"),),
        ScriptDecision(Action.CONFIRM_TYPING_NAME, (Decision(Action.CONFIRM, (), "", None),)),
    )
    assert classify(notxt).kind is GateKind.BLOCK


@pytest.mark.parametrize(
    ("typed", "ok"),
    [
        ("prod-db", True),
        ("prod-db ", False),
        (" prod-db", False),
        ("PROD-DB", False),
        ("", False),
        (None, False),
        ("prod-db\n", False),
    ],
)
def test_accepts_texto_exacto(typed, ok):
    g = classify(plan(Action.CONFIRM_TYPING_NAME, "prod-db"))
    assert accepts(g, typed) is ok


def test_confirmation_for_cada_tipo():
    p = plan(Action.CONFIRM_TYPING_NAME, "x")
    assert confirmation_for(p, classify(p), "x") == Confirmation(7, "x")
    p = plan(Action.CONFIRM)
    assert confirmation_for(p, classify(p), "") == Confirmation(7, None)
    p = plan(Action.ALLOW)
    assert confirmation_for(p, classify(p), None) is None
