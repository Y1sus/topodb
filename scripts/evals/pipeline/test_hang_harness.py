# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta (sin Docker): marcas del registro recortado, vigilante de atascos y medición de teclas.
import ast
import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_socket import disable_socket, enable_socket
from textual.app import App, ComposeResult
from textual.widgets import TextArea

EVALS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EVALS), str(EVALS / "e2e")]
from hang_watch import HangWatch  # noqa: E402
from tdb_tui import notifications as notes  # noqa: E402
from tui_exit_helpers import LogMark, Tui, key_to_screen  # noqa: E402


@pytest.fixture(autouse=True)
def _unix_sockets():
    """asyncio necesita su self-pipe; TCP sigue bloqueado."""
    enable_socket()
    disable_socket(allow_unix_socket=True)


def fake_tui(log: list) -> Tui:
    app = SimpleNamespace(notifications_log=log)
    return Tui(app, None, None, None, "")


def note(text: str) -> notes.Notice:
    return notes.Notice(text, "information")


def test_mark_survives_the_log_cap():
    log: list = []
    for i in range(notes.CAP):
        notes.record(log, note(f"previo {i}"))
    t = fake_tui(log)
    since = t.mark()
    assert t.notices(since) == []
    notes.record(log, note("Ejecución completada"))
    assert t.notices(since) == ["Ejecución completada"]


def test_mark_rotated_out_returns_everything_left():
    log: list = []
    notes.record(log, note("marca"))
    t = fake_tui(log)
    since = t.mark()
    for i in range(notes.CAP + 5):
        notes.record(log, note(f"nuevo {i}"))
    assert t.notices(since) == [n.message for n in log] and len(t.notices(since)) == notes.CAP


def test_mark_on_empty_log_and_no_mark_see_all():
    log: list = []
    t = fake_tui(log)
    since = t.mark()
    assert since == LogMark(None)
    notes.record(log, note("a"))
    assert t.notices(since) == t.notices() == ["a"]


def test_watch_dumps_once_per_stall_with_tasks_and_threads(tmp_path):
    async def deepest_wait() -> None:
        await asyncio.sleep(0.6)

    async def go() -> HangWatch:
        with HangWatch("prueba", 0.2, tmp_path) as watch:
            watch.loop = asyncio.get_running_loop()
            watch.describe = lambda: "run_state: atascado\n"
            watch.beat("ejecución")
            await deepest_wait()
        return watch

    watch = asyncio.run(go())
    text = watch.path.read_text(encoding="utf-8")
    assert watch.dumps == 1
    assert "fase: ejecución" in text and "run_state: atascado" in text
    assert "--- tareas ---" in text and "most recent call first" in text
    assert "deepest_wait" in text and "sleep" in text


def test_watch_stays_silent_while_beating(tmp_path):
    with HangWatch("viva", 0.5, tmp_path) as watch:
        for _ in range(8):
            time.sleep(0.1)
            watch.beat()
    assert watch.dumps == 0 and not watch.path.exists()


class Editor(App):
    block = 0.0

    def compose(self) -> ComposeResult:
        yield TextArea("uno\ndos\ntres")

    def on_text_area_selection_changed(self) -> None:
        time.sleep(self.block)


def measure(block: float, key: str) -> float:
    async def go() -> float:
        app = Editor()
        async with app.run_test() as pilot:
            editor = app.query_one(TextArea)
            editor.focus()
            await pilot.pause()
            app.block = block
            return await key_to_screen(SimpleNamespace(app=app, editor=editor), key, limit=1.0)

    return asyncio.run(go())


def test_key_to_screen_detects_a_blocked_cursor_move():
    assert measure(0.4, "down") >= 0.4


def test_key_to_screen_reports_a_key_without_effect_as_the_limit():
    assert measure(0.0, "up") == 1.0


def test_exit_evals_that_write_tables_run_in_their_engine_lane():
    """Sin motor en el id caen en el carril «misc», en paralelo con el que usa esas tablas."""
    source = (EVALS / "e2e" / "test_tui_exit_eval.py").read_text(encoding="utf-8")
    stray = [
        fn.name
        for fn in ast.parse(source).body
        if isinstance(fn, ast.FunctionDef)
        and fn.name.startswith("test_")
        and "ctx.verifier(" in ast.get_source_segment(source, fn)
        and "engine" not in [a.arg for a in fn.args.args]
    ]
    assert stray == []
