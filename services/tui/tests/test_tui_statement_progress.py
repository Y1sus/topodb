# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Varias sentencias en una línea (margen, tiempos, detalle) y el registro por sentencia.
from __future__ import annotations

import re
import threading
from datetime import datetime

from fake_session import FakeFactory
from tdb_session.api import OnFailure
from tdb_tui import widgets
from tdb_tui.mark_detail import MarkDetailModal
from tdb_tui.marks import MarkState
from tdb_tui.runlog import finished_entry, masked, started_entry
from tdb_tui.widgets import LOG_CHUNK
from textual.widgets import RichLog
from tui_helpers import make_app, open_conn, run, settle, wait_for, wait_screen

LINE = "select 1; select bad; select 3;"
SCRIPT = "select 0;\n" + LINE
STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}"
AT = datetime(2026, 11, 30, 9, 5, 7, 42_000)


def app_with(tmp_path, **opts):
    return make_app(tmp_path, FakeFactory(session_opts={"real_parse": True, **opts}))


def painted_log(app) -> str:
    log = app.results.query_one("#msglog", RichLog)
    return "\n".join(strip.text.rstrip() for strip in log.lines)


def test_tres_en_una_linea_con_la_de_en_medio_fallida(tmp_path):
    async def go():
        app = app_with(tmp_path, fail_on="bad")
        async with app.run_test(size=(160, 45), tooltips=True) as pilot:
            ed = await open_conn(app, pilot, "loc", SCRIPT)
            ed.focus()
            app.set_on_failure(OnFailure.CONTINUE)
            await pilot.press("f6")
            await settle(app, pilot)
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            states = [m.state for m in ed.marks.by_row()[1]]
            assert states == [MarkState.OK, MarkState.ERROR, MarkState.OK]
            assert ed.marks.first_rows()[1].state is MarkState.ERROR
            line = ed.render_line(1).text
            assert line[1] == app.icon("mark-err")
            assert re.search(r"select 3;\s+1 ms · 1 ms · 1 ms · 2\) boom", line), line
            await pilot.hover(ed, offset=(2, 2))  # borde del editor y segunda línea
            await pilot.pause()
            tip = ed.tooltip.plain
            assert [f"{n})" in tip for n in (1, 2, 3)] == [True] * 3
            assert "2) select bad\n" in tip and "con error" in tip and tip.count("correcta") == 2
            ed.move_cursor((0, 0))
            await pilot.press("alt+n")
            assert ed.cursor_location[0] == 1
            await pilot.press("alt+i")
            modal = await wait_screen(app, pilot, MarkDetailModal)
            assert "Sentencia 3 de 3: select 3" in modal.text
            assert "Mensaje del servidor: boom" in modal.text

    run(go())


def test_registro_en_vivo_con_fecha_base_sentencia_y_resultado(tmp_path):
    gate = threading.Event()

    async def go():
        app = app_with(tmp_path, warn_on="select 1")
        async with app.run_test(size=(160, 45)) as pilot:
            ed = await open_conn(app, pilot, "loc", "select 1;\nselect 2;")
            ed.focus()
            session = app.sessions["loc"]
            session.hold_at, session.release = 2, gate
            await pilot.press("f6")
            app.results.query_one("#res-tabs").active = "msg-pane"
            await wait_for(lambda: "> select 2" in painted_log(app), pilot)
            live = painted_log(app)  # la segunda sigue ejecutándose
            assert re.search(rf"{STAMP}  \(sin base\)> select 1", live), live
            assert re.search(rf"{STAMP}  \[1/2\] aviso: Data truncated", live)
            assert re.search(rf"{STAMP}  \[1/2\] completada en 1 ms · \d+ filas", live)
            assert "[2/2]" not in live
            gate.set()
            await settle(app, pilot)
            await wait_for(lambda: app.run_state is None, pilot)
            await wait_for(lambda: "completada: 2/2" in painted_log(app), pilot)
            assert "[2/2] completada en 1 ms" in painted_log(app)
            reports = app.results.message_lines
            assert len(reports) == 3 and reports[0].startswith("[1/2] OK")

    try:
        run(go())
    finally:
        gate.set()


def test_registro_literal_sin_controles_ni_contrasenas():
    statement = "CREATE USER a IDENTIFIED BY 'Zz9-secreta';\x1b]0;x\x07 [b]x[/]"

    shown, hidden = masked(statement)
    start = started_entry(AT, "app\x1b[2J", shown)
    assert hidden and "Zz9-secreta" not in start and "\x1b" not in start and "[b]x[/]" in start
    assert start.startswith("2026-11-30 09:05:07.042  app")
    end = finished_entry(
        AT, "[1/1]", 0.6014, error="near \x9b31m\nline 2", warnings=("Warning 1292: w",)
    )
    assert end.split("\n") == [
        "2026-11-30 09:05:07.042  [1/1] aviso: Warning 1292: w",
        "2026-11-30 09:05:07.042  [1/1] ERROR tras 601 ms: near <U+009B>31m",
        "    line 2",
    ]
    assert "(sin base)> x" in started_entry(AT, None, "x")
    assert len(started_entry(AT, "d", "x" * 100_000)) < 4100
    cut = finished_entry(AT, "[1/1]", 2, error="cortada", cancelled=True)
    assert cut.endswith("cancelada tras 2000 ms: cortada")


ENTRIES = ["uno", "", "dos\ntres", "cuatro", ""]


def test_una_escritura_por_tanda_pinta_lo_mismo_que_una_por_entrada(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            app.results.query_one("#res-tabs").active = "msg-pane"
            await settle(app, pilot)
            log = app.results.query_one("#msglog", RichLog)
            log.clear()
            app.results._log, app.results._written = list(ENTRIES), 0
            while app.results.flush_messages(limit=2):
                pass
            await settle(app, pilot)
            batched = [s.text.rstrip() for s in log.lines]
            log.clear()
            from rich.text import Text

            for entry in ENTRIES:
                log.write(Text(entry))
            await settle(app, pilot)
            assert batched == [s.text.rstrip() for s in log.lines]

    run(go())


def test_cerrar_con_el_registro_pendiente_no_falla(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            app.results._log = [f"entrada {i}" for i in range(500)]
            app.results._written = 0
            app._flush_loop()
            app.exit()
            await pilot.pause()
        app._tick()
        app._flush_loop()

    run(go())


def spy_writes(log) -> list[int]:
    sizes: list[int] = []
    original = log.write

    def write(content, *args, **kwargs):
        sizes.append(content.plain.count("\n") + 1)
        return original(content, *args, **kwargs)

    log.write = write
    return sizes


def test_mensajes_oculto_no_acumula_y_al_abrir_pinta_por_tandas(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            log = app.results.query_one("#msglog", RichLog)
            sizes = spy_writes(log)
            entries = [f"entrada {i}" for i in range(LOG_CHUNK * 4 + 7)]
            app.results.add_messages(entries)
            app._flush_loop()
            await pilot.pause()
            assert sizes == [] and not log._deferred_renders
            assert app.results.log_pending and app._flush_timer is None
            app.results.query_one("#res-tabs").active = "msg-pane"
            await wait_for(lambda: not app.results.log_pending, pilot, 3)
            await settle(app, pilot)
            assert max(sizes) <= LOG_CHUNK and sum(sizes) == len(entries)
            assert painted_log(app).split("\n") == entries
            app.results.query_one("#res-tabs").active = "res-pane"
            await pilot.pause()
            app.results.add_messages(["tardía"])
            app._flush_loop()
            app.results.query_one("#res-tabs").active = "msg-pane"
            await wait_for(lambda: not app.results.log_pending, pilot, 3)
            await settle(app, pilot)
            assert painted_log(app).split("\n") == [*entries, "tardía"]

    run(go())


def test_mensajes_no_pinta_lo_que_el_tope_de_lineas_recortaria(tmp_path, monkeypatch):
    monkeypatch.setattr(widgets, "LOG_LINES", 50)

    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_conn(app, pilot, "loc", "select 1;")
            sizes = spy_writes(app.results.query_one("#msglog", RichLog))
            app.results.add_messages([f"entrada {i}" for i in range(500)])
            app.results.query_one("#res-tabs").active = "msg-pane"
            await wait_for(lambda: not app.results.log_pending, pilot, 3)
            await settle(app, pilot)
            assert sum(sizes) == 50
            assert painted_log(app).split("\n") == [f"entrada {i}" for i in range(450, 500)]

    run(go())
