# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Resalte de la sentencia a ejecutar, marcas en la línea, barra de actividad y avisos (con Pilot).
import random

import pytest
from fake_session import FakeFactory, Forced
from tdb_contracts import Action
from tdb_session.api import OnFailure, Scope
from tdb_tui.app import ExportState
from tdb_tui.data_panel import DataTabBar
from tdb_tui.marks import MarkState, target_of
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.screens import BlockedModal, ConfirmRunModal
from tdb_tui.theme import SPINNER_FRAMES
from textual.geometry import Offset, Region
from textual.widgets import Static, Tabs
from textual.widgets._toast import Toast
from tui_helpers import (
    SIZE,
    click_when_idle,
    gate_sample,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    wait_for,
    wait_screen,
)

SPIN = set(SPINNER_FRAMES["unicode"])
FACTORY_OPTS = {"real_parse": True}


def app_with(tmp_path, highlight=False, **opts):
    app = make_app(tmp_path, FakeFactory(session_opts={**FACTORY_OPTS, **opts}))
    app.statement_highlight = highlight  # apagado por defecto: solo la línea del cursor
    return app


async def prep(app, pilot, script, conn="loc"):
    ed = await open_conn(app, pilot, conn, script)
    ed.focus()
    await pilot.pause()
    return ed, app.sessions[conn]


def clock(app, start=1000.0):
    now = [start]
    app.now = lambda: now[0]
    return now


def line_text(ed, y=0):
    return ed.render_line(y).text


def margin(ed, y=0):
    return line_text(ed, y)[1]  # la marca va antes del número, con un margen a cada lado


def mark_state(ed, row=0):
    m = ed.marks.first_rows().get(row)
    return m.state if m else None


def stmt_span(statements):
    return (
        min(s.start for s in statements),
        max(s.end if s.end is not None else s.start + len(s.text) for s in statements),
    )


async def run_and_wait(app, pilot, key="f5"):
    await pilot.press(key)
    await settle(app, pilot)
    await wait_for(lambda: app.run_state is None, pilot)
    await settle(app, pilot)


# ------------------------------------------------------------------ P2: resalte


def make_script(rng, n):
    pieces = [
        "select {i};",
        "select a,\n  b\nfrom t{i}\nwhere x = ';';",
        "-- nota {i}\nupdate t set a = {i};",
        "delete from t where id = {i};",
        "/* bloque */ select {i}",
    ]
    out = []
    for i in range(n):
        out.append(rng.choice(pieces).format(i=i))
    return rng.choice(["\n", "\n\n", " ", "\n  "]).join(out) + rng.choice(["", "\n", "  "])


def sample_positions(text, rng, k=14):
    """Bordes de cada sentencia, huecos entre ellas, tras el último `;`, extremos y azar."""
    marks = {0, len(text)}
    for i, ch in enumerate(text):
        if ch in ";\n":
            marks.update({i, i + 1, i + 2})
    pool = sorted(p for p in marks if 0 <= p <= len(text))
    rng.shuffle(pool)
    return sorted({0, len(text), *pool[:k]})


async def drive_target(app, pilot, ed, pos):
    """Mueve el cursor, analiza como la app (sin esperar el retardo) y devuelve el resultado."""
    row, col = ed.document.get_location_from_index(pos)
    ed.move_cursor((row, col))
    await pilot.pause()
    app._compute_target(ed)
    await settle(app, pilot)


def tinted_rows(app, ed):
    """Filas del documento (visibles, con el ajuste de línea) cuyo cuerpo lleva el fondo."""
    tint, mid, _line = (c.lower() for c in app.statement_colors())
    top = ed.scroll_offset.y
    wd = ed.wrapped_document
    out = set()
    for y in range(min(wd.height - top, ed.size.height)):
        body = row_bgs(ed, y)[0]
        if tint in body or mid in body:
            out.add(wd.offset_to_location(Offset(0, top + y))[0])
    return out


def visible_rows(ed, rows):
    """Filas del documento de `rows` que alcanzan a verse en el editor."""
    top, wd = ed.scroll_offset.y, ed.wrapped_document
    shown = {
        wd.offset_to_location(Offset(0, top + y))[0]
        for y in range(min(wd.height - top, ed.size.height))
    }
    return set(rows) & shown


@pytest.mark.parametrize("n", gate_sample([1, 2, 3, 5, 8, 12, 20, 4, 6, 7, 9, 10, 11, 14, 17], 5))
def test_propiedad_la_sentencia_resaltada_es_la_que_plan_cursor_ejecutaria(tmp_path, n):
    """Por el camino real de la app: cursor, `_request`, `statements`, `target_of` y el pintado."""

    async def go():
        app = app_with(tmp_path, highlight=True)
        async with app.run_test(size=(120, 60)) as pilot:
            text = make_script(random.Random(n), n)  # noqa: S311
            ed, s = await prep(app, pilot, text)
            for pos in sample_positions(text, random.Random(n + 1)):  # noqa: S311
                await drive_target(app, pilot, ed, pos)
                ran = s.plan(text, Scope.CURSOR, cursor=pos).statements  # lo que f5 ejecutaría
                want = target_of(ran, text)
                assert ed.target == want, (n, pos)
                if want is None:
                    assert tinted_rows(app, ed) == set()
                else:
                    assert (want.start, want.end) == stmt_span(ran)
                    rows = set(range(want.first, want.last + 1))
                    assert tinted_rows(app, ed) == visible_rows(ed, rows), (n, pos)
            assert not any(c.script == "" for c in s.plan_calls)

    run(go())


def test_la_peticion_del_resalte_es_la_misma_que_la_de_ejecutar(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            text = "select 1;\nselect 2;\n\nselect 3;"
            ed, s = await prep(app, pilot, text)
            for pos in gate_sample(range(len(text) + 1), 6):
                row, col = ed.document.get_location_from_index(pos)
                ed.move_cursor((row, col))
                req = app._request(ed, False)
                shown = s.statements(
                    req.script, req.scope, start=req.start, end=req.end, cursor=req.cursor
                )
                planned = s.plan(
                    req.script, req.scope, start=req.start, end=req.end, cursor=req.cursor
                ).statements
                assert shown == planned
            from textual.widgets.text_area import Selection

            ed.selection = Selection((0, 3), (1, 4))
            req = app._request(ed, False)
            assert req.scope is Scope.SELECTION
            shown = s.statements(
                req.script, req.scope, start=req.start, end=req.end, cursor=req.cursor
            )
            assert (
                shown
                == s.plan(
                    req.script, req.scope, start=req.start, end=req.end, cursor=req.cursor
                ).statements
            )
            assert shown and all(3 <= x.start and x.end <= 14 for x in shown)

    run(go())


def test_barra_en_80_columnas_conserva_ambiente_y_solo_lectura_durante_una_ejecucion(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=(80, 24)) as pilot:
            ed, s = await prep(app, pilot, "select 1;", conn="prod")
            s.release.clear()
            s.hold_at = 1
            await pilot.press("f5")
            await wait_for(lambda: ed.marks.animated, pilot)
            app.anim_tick()
            bar = app.query_one("#status")
            text = str(bar.render())
            assert "[production]" in text and "SOLO LECTURA" in text
            assert len(text) <= bar.content_size.width
            assert any(g in text for g in SPIN)
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)

    run(go())


def test_el_cursor_pinta_la_sentencia_tras_150_ms_y_la_barra_dice_ejecutara(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            text = "select 1;\nselect\n  2\nfrom t;"
            ed, s = await prep(app, pilot, text)
            ed.move_cursor((2, 1))
            await wait_for(lambda: ed.target is not None and ed.target.first == 1, pilot)
            assert (ed.target.first, ed.target.last) == (1, 3)
            bar = str(app.query_one("#status").render())
            assert "Ejecutará: líneas 2-4" in bar
            ed.move_cursor((0, 2))
            await wait_for(lambda: ed.target is not None and ed.target.first == 0, pilot)
            assert "Ejecutará: línea 1" in str(app.query_one("#status").render())
            assert s.plan_calls == []
            assert s.statements_calls

    run(go())


def test_mover_el_cursor_muchas_veces_analiza_una_sola_vez_y_sin_plan(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\nselect 2;\nselect 3;\nselect 4;")
            await wait_for(lambda: ed.target is not None, pilot)
            s.statements_calls.clear()
            for row in (0, 1, 2, 3, 2, 1, 0, 3):
                ed.move_cursor((row, 2))
            await pilot.pause(0.05)
            assert s.statements_calls == []  # nada mientras se mueve (retardo 150 ms)
            await wait_for(lambda: len(s.statements_calls) >= 1, pilot)
            await settle(app, pilot)
            assert len(s.statements_calls) == 1
            assert s.plan_calls == []
            assert ed.target.first == 3

    run(go())


def test_editar_mantiene_el_resalte_hasta_reanalizar_y_sin_sesion_no_hay(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            await wait_for(lambda: ed.target is not None, pilot)
            ed.insert("x", (0, 0))
            await pilot.pause()
            assert ed.target is not None  # ya no se apaga al teclear (parpadeaba)
            await wait_for(lambda: ed.target is not None, pilot)
            s.plan_exc = RuntimeError("no analiza")
            ed.insert("y", (0, 0))
            await pilot.pause(0.3)
            await settle(app, pilot)
            assert ed.target is None
            assert "Ejecutará" not in str(app.query_one("#status").render())

    run(go())


def test_sin_sesion_no_se_resalta_nada(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed = app.active_editor()
            ed.text = "select 1;"
            await pilot.pause(0.3)
            assert ed.target is None

    run(go())


def row_bgs(ed, y):
    """Fondos (hex) del cuerpo de la línea y del margen, en celdas visibles."""
    strip = ed.render_line(y)
    gw = ed.gutter_width

    def hexes(part):
        return {
            seg.style.bgcolor.get_truecolor().hex.lower()
            for seg in part
            if seg.style is not None and seg.style.bgcolor is not None
        }

    return hexes(strip.crop(gw)), hexes(strip.crop(0, gw))


def test_el_fondo_sutil_cubre_las_lineas_de_la_sentencia_incluida_la_del_cursor(tmp_path):
    async def go():
        app = app_with(tmp_path, highlight=True)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\nselect\n  2\nfrom t;\nselect 5;")
            ed.move_cursor((2, 1))
            await wait_for(lambda: ed.target is not None and ed.target.first == 1, pilot)
            tint, mid, line = (c.lower() for c in app.statement_colors())
            body = {y: row_bgs(ed, y)[0] for y in range(5)}
            gutter = {y: row_bgs(ed, y)[1] for y in range(5)}
            assert tint in body[1] and tint in body[3]  # filas de la sentencia, sin cursor
            assert mid in body[2] and tint not in body[2]  # fila del cursor: tono medio
            assert tint not in body[0] | body[4]  # fuera de la sentencia: sin resalte
            assert tint not in set().union(*gutter.values())  # el margen no se tiñe
            assert {r.cell_length for r in (ed.render_line(y) for y in range(5))} == {
                ed.render_line(0).cell_length
            }
            ed.move_cursor((0, 2))
            await wait_for(lambda: ed.target is not None and ed.target.first == 0, pilot)
            assert mid in row_bgs(ed, 0)[0]  # sentencia de una línea con el cursor: visible
            assert tint not in row_bgs(ed, 1)[0]

    run(go())


# ------------------------------------------------------------------ P2b: línea en ejecución


def test_spinner_y_contador_avanzan_en_la_linea_correcta_con_ejecucion_sostenida(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 0;\nselect sleep(5);\nselect 2;")
            now = clock(app)
            s.release.clear()
            s.hold_at = 1
            ed.move_cursor((1, 3))
            await pilot.press("f5")
            await wait_for(lambda: ed.marks.animated, pilot)
            assert mark_state(ed, 1) is MarkState.RUNNING
            assert mark_state(ed, 0) is None and mark_state(ed, 2) is None
            assert margin(ed, 1) in SPIN and margin(ed, 0) not in SPIN
            assert line_text(ed, 1).rstrip().endswith("0 ms")
            glyphs = {margin(ed, 1)}
            for _step in (1, 2, 3):
                now[0] += 0.4
                app.anim_tick()
                glyphs.add(margin(ed, 1))
            assert len(glyphs) == 4
            assert line_text(ed, 1).rstrip().endswith("1 s")
            now[0] += 2.5
            app.anim_tick()
            assert line_text(ed, 1).rstrip().endswith("3 s")
            now[0] += 64
            app.anim_tick()
            assert line_text(ed, 1).rstrip().endswith("1:07")
            assert margin(ed, 0) not in SPIN | {"✓"}
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert margin(ed, 1) == "✓"
            assert mark_state(ed, 1) is MarkState.OK

    run(go())


def test_el_tick_refresca_solo_la_linea_afectada_nunca_el_editor_entero(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 0;\nselect sleep(5);\nselect 2;")
            clock(app)
            s.release.clear()
            s.hold_at = 1
            ed.move_cursor((1, 3))
            await pilot.press("f5")
            await wait_for(lambda: ed.marks.animated, pilot)
            calls = []
            real = ed.refresh

            def spy(*regions, **kw):
                calls.append((regions, kw))
                return real(*regions, **kw)

            ed.refresh = spy
            app.anim_tick()
            ed.refresh = real
            ed_calls = [c for c in calls if c[0]]
            assert ed_calls, "el tick debe refrescar la línea del spinner"
            for regions, _ in calls:
                assert len(regions) == 1 and isinstance(regions[0], Region)
                assert regions[0].height == 1 and regions[0].y == 1
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)

    run(go())


def test_terminada_ok_error_y_cancelada_dejan_su_marca_con_tiempo(tmp_path):
    async def go():
        app = app_with(tmp_path, fail_on="bad")
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            await run_and_wait(app, pilot)
            assert margin(ed) == "✓" and mark_state(ed) is MarkState.OK
            assert line_text(ed).rstrip().endswith("1 ms")
            ed.text = "select bad;"
            await run_and_wait(app, pilot)
            assert margin(ed) == "✗" and mark_state(ed) is MarkState.ERROR
            assert "boom: error simulado" in line_text(ed)
            ed.text = "select 3;"
            s.release.clear()
            s.hold_at = 1
            await pilot.press("f5")
            await wait_for(lambda: ed.marks.animated, pilot)
            await pilot.press("escape")
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert margin(ed) == "⊘" and mark_state(ed) is MarkState.CANCELLED
            s.release.set()

    run(go())


def test_iconos_en_modo_ascii(tmp_path):
    async def go():
        app = app_with(tmp_path, fail_on="bad")
        async with app.run_test(size=SIZE) as pilot:
            app.icon_mode = "ascii"
            ed, s = await prep(app, pilot, "select 1;\nselect bad;")
            app.on_failure = OnFailure.CONTINUE
            await run_and_wait(app, pilot, "f6")
            assert margin(ed, 0) == "v" and margin(ed, 1) == "x"

    run(go())


def test_script_de_3_sentencias_cada_linea_tiene_su_propio_estado(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\nselect 2;\nselect 3;")
            s.release.clear()
            s.hold_at = 2
            await pilot.press("f6")
            await wait_for(lambda: mark_state(ed, 1) is MarkState.RUNNING, pilot)
            assert [margin(ed, y) for y in (0, 1, 2)][0] == "✓"
            assert margin(ed, 1) in SPIN
            assert margin(ed, 2) == "●"
            assert [mark_state(ed, y) for y in range(3)] == [
                MarkState.OK,
                MarkState.RUNNING,
                MarkState.QUEUED,
            ]
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert [margin(ed, y) for y in range(3)] == ["✓", "✓", "✓"]

    run(go())


def test_script_con_ok_aviso_error_y_cero_filas_muestra_cada_estado(tmp_path):
    async def go():
        app = app_with(tmp_path, fail_on="bad", zero_on="a=1")
        async with app.run_test(size=SIZE) as pilot:
            script = "select 1;\nupdate t set a=1;\nselect bad;\nselect 4;"
            ed, s = await prep(app, pilot, script)
            app.on_failure = OnFailure.CONTINUE
            await run_and_wait(app, pilot, "f6")
            assert [margin(ed, y) for y in range(4)] == ["✓", "⚠", "✗", "✓"]
            assert "0 filas afectadas" in line_text(ed, 1)

    run(go())


def test_las_marcas_persisten_al_ejecutar_otra_sentencia_y_se_borran_al_editar_la_suya(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\nselect 2;\nselect 3;")
            ed.move_cursor((0, 1))
            await run_and_wait(app, pilot)
            ed.move_cursor((2, 1))
            await run_and_wait(app, pilot)
            assert [margin(ed, y) for y in (0, 1, 2)] == ["✓", " ", "✓"]
            ed.insert("x", (1, 0))
            await pilot.pause()
            assert [margin(ed, y) for y in (0, 1, 2)] == ["✓", " ", "✓"]
            ed.insert("\n", (0, 0))
            await pilot.pause()
            assert [margin(ed, y) for y in range(4)] == [" ", "✓", " ", "✓"]
            ed.insert("z", (1, 3))
            await pilot.pause()
            assert [margin(ed, y) for y in range(4)] == [" ", " ", " ", "✓"]

    run(go())


def test_cambiar_de_base_activa_borra_las_marcas_terminadas(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            await run_and_wait(app, pilot)
            assert margin(ed) == "✓"
            s.use_database("other")
            await wait_for(lambda: not ed.marks.marks, pilot)
            assert margin(ed) == " "

    run(go())


def test_reconectar_borra_las_marcas(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            await run_and_wait(app, pilot)
            app.reconnect("loc")
            await wait_for(lambda: not ed.marks.marks, pilot)

    run(go())


def test_el_resultado_de_explain_y_las_cargas_laterales_no_dejan_marcas(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            await pilot.press("f7")
            await settle(app, pilot)
            await wait_for(lambda: app.run_state is None, pilot)
            assert ed.marks.marks == []

    run(go())


def test_pasar_el_raton_por_el_margen_muestra_el_detalle(tmp_path):
    async def go():
        app = app_with(tmp_path, fail_on="bad")
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select bad;")
            await run_and_wait(app, pilot)
            await pilot.hover(ed, offset=(2, 1))
            await pilot.pause()
            assert ed.tooltip and ed.tooltip.plain.startswith("con error")
            await pilot.hover(ed, offset=(20, 1))
            await pilot.pause()
            assert not ed.tooltip

    run(go())


# ------------------------------------------------------------------ guard en tiempo de ejecución


def test_confirmacion_pendiente_marca_advertencia_confirmar_corre_y_queda_ok(tmp_path):
    async def go():
        app = app_with(tmp_path, forced=Forced(Action.CONFIRM, reason="DELETE sin WHERE"))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "delete from t;")
            assert s.plan_calls == []
            await pilot.press("f5")
            await wait_screen(app, pilot, ConfirmRunModal)
            assert margin(ed) == "⚠" and mark_state(ed) is MarkState.WAITING
            assert "esperando confirmación" in line_text(ed)
            assert s.run_calls == []
            await click_when_idle(app, pilot, "#confirm")
            await settle(app, pilot)
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert len(s.run_calls) == 1
            assert margin(ed) == "✓"

    run(go())


def test_confirmacion_declinada_queda_cancelada_y_no_llama_a_run(tmp_path):
    async def go():
        app = app_with(tmp_path, forced=Forced(Action.CONFIRM, reason="DELETE sin WHERE"))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "delete from t;")
            await pilot.press("f5")
            await wait_screen(app, pilot, ConfirmRunModal)
            await click_when_idle(app, pilot, "#cancel")
            await settle(app, pilot)
            assert s.run_calls == []
            assert margin(ed) == "⊘" and mark_state(ed) is MarkState.CANCELLED
            assert s.declined

    run(go())


def test_bloqueo_del_guard_marca_escudo_con_la_regla_y_no_llama_a_run(tmp_path):
    async def go():
        app = app_with(tmp_path, forced=Forced(Action.BLOCK, reason="regla read_only"))
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "delete from t;")
            await pilot.press("f5")
            await wait_screen(app, pilot, BlockedModal)
            assert margin(ed) == "🛡" and mark_state(ed) is MarkState.BLOCKED
            assert "regla read_only" in line_text(ed)
            assert s.run_calls == []

    run(go())


def test_confirmacion_solo_en_la_sentencia_peligrosa_de_un_script(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\ndelete from t;")
            await pilot.press("f6")
            await wait_screen(app, pilot, ConfirmRunModal)
            assert [margin(ed, 0), margin(ed, 1)] == ["●", "⚠"]
            await click_when_idle(app, pilot, "#cancel")
            await settle(app, pilot)
            assert [margin(ed, 0), margin(ed, 1)] == ["⊘", "⊘"]
            assert s.run_calls == []

    run(go())


# ------------------------------------------------------------------ barra de actividad


def test_barra_de_actividad_muestra_que_se_ejecuta_el_tiempo_y_esc(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select sleep(10);")
            now = clock(app)
            s.release.clear()
            s.hold_at = 1
            await pilot.press("f5")
            await wait_for(lambda: ed.marks.animated, pilot)
            now[0] += 7
            app.anim_tick()
            bar = str(app.query_one("#status").render())
            assert any(g in bar for g in SPIN)
            assert "Local MySQL" in bar and "select sleep(10)" in bar
            assert "0:07" in bar and "esc para cancelar" in bar  # pasó de 3 s
            info = str(app.query_one("#res-info").render())
            assert "Ejecutando…" in info and "0:07" in info
            tab = str(app.editors.query_one(Tabs).query("Tab").first().label)
            assert any(g in tab for g in SPIN)
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            await wait_for(lambda: app._anim is None, pilot)
            bar = str(app.query_one("#status").render())
            assert "0:07" not in bar and not any(g in bar for g in SPIN)
            assert "Ejecutando" not in str(app.query_one("#res-info").render())
            tab = str(app.editors.query_one(Tabs).query("Tab").first().label)
            assert not any(g in tab for g in SPIN)

    run(go())


def test_antes_de_3_s_estilo_normal_y_con_varias_tareas_cuenta_en_curso(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            now = clock(app)
            s.release.clear()
            s.hold_at = 1
            await pilot.press("f5")
            await wait_for(lambda: ed.marks.animated, pilot)
            now[0] += 1
            app.anim_tick()
            bar = str(app.query_one("#status").render())
            assert "esc cancela" in bar and "para cancelar" not in bar
            app.connecting.add("prod")
            now[0] += 0.5
            app.anim_tick()
            bar = str(app.query_one("#status").render())
            assert "2 en curso" in bar
            app.connecting.discard("prod")
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)

    run(go())


def test_exportacion_muestra_filas_y_velocidad(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await prep(app, pilot, "select 1;")
            now = clock(app)
            app.export_state = ExportState("loc", tmp_path / "datos.csv", "csv", started=now[0])
            app.export_state.rows = 12400
            now[0] += 4
            items = app.activities()
            assert items[0].kind == "export" and items[0].cancel
            assert items[0].extra == "12 400 filas · 3 100 filas/s"
            app.anim_tick()
            assert "Exportando… 12 400 filas" in str(app.query_one("#res-info").render())
            app.export_state = None
            app.anim_tick()
            assert app._anim is None

    run(go())


def test_el_temporizador_se_detiene_cuando_no_queda_nada(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            assert app._anim is None
            await run_and_wait(app, pilot)
            await wait_for(lambda: app._anim is None, pilot)

    run(go())


def test_pestana_de_datos_con_spinner_mientras_carga(tmp_path):
    async def go():
        from tui_helpers import settle_data, tree_find

        app = app_with(tmp_path, rows=50)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            await settle(app, pilot)
            s = app.sessions["loc"]
            s.release.clear()
            s.pause_at = 1
            node = tree_find(tree, "users")
            await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
            await wait_for(lambda: app.data_panel.current and app.data_panel.current.loading, pilot)
            app.anim_tick()
            bar = app.query_one(DataTabBar)
            assert any(g in bar.render().plain for g in SPIN)
            assert any(a.kind == "data" for a in app.activities())
            s.release.set()
            await settle_data(app, pilot)
            await wait_for(lambda: app._anim is None, pilot)
            assert not any(g in bar.render().plain for g in SPIN)

    run(go())


# ------------------------------------------------------------------ avisos


def test_avisos_rutinarios_no_salen_emergentes_pero_siguen_en_el_registro(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;")
            app.notifications_log.clear()
            # retenida: «Ejecutando…» solo se avisa si la ejecución no ha terminado ya
            s.release.clear()
            s.hold_at = 1
            await pilot.press("f5")
            await wait_for(lambda: "Ejecutando…" in notices(app), pilot)
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            log = [n.message for n in app.notifications_log]
            assert any(m.startswith("Ejecución completada") for m in log)
            assert any("filas cargadas" in m for m in log)
            shown = [n.message for n in app._notifications]
            assert not any(
                m.startswith(("Ejecutando", "Ejecución completada")) or "filas cargadas" in m
                for m in shown
            )

    run(go())


@pytest.mark.parametrize("burst", gate_sample([1, 2, 3, 4, 7, 20, 50], 4))
def test_nunca_mas_de_3_avisos_visibles_y_todos_quedan_en_el_registro(tmp_path, burst):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.notifications_log.clear()
            for i in range(burst):
                app.notify(f"aviso {i}", severity=("information", "warning", "error")[i % 3])
            await pilot.pause()
            await pilot.pause()
            assert len(app._notifications) <= 3
            assert len(app.notifications_log) == burst
            assert len(app.screen.query(Toast)) <= 3

    run(go())


def test_repetidos_en_1_s_se_fusionan_y_los_errores_nunca(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            for _ in range(3):
                app.notify("200 filas")
                await pilot.pause()
            msgs = [n.message for n in app._notifications]
            assert msgs == ["200 filas ×3"]
            for _ in range(3):
                app.notify("falló", severity="error")
                await pilot.pause()
            errs = [n.message for n in app._notifications if n.severity == "error"]
            assert errs == ["falló"] * 3
            assert len([n for n in app.notifications_log if n.message == "falló"]) == 3

    run(go())


def test_un_error_no_se_pierde_ante_una_rafaga_de_avisos_informativos(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.notify("se rompió", severity="error")
            for i in range(10):
                app.notify(f"info {i}")
                await pilot.pause()
            assert len(app._notifications) == 3
            assert "se rompió" in [n.message for n in app._notifications]

    run(go())


def test_tiempos_por_severidad(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.notify("a")
            app.notify("b", severity="warning")
            app.notify("c", severity="error")
            app.notify("d", severity="information", timeout=8)
            await pilot.pause()
            got = {n.message: n.timeout for n in app._notifications}
            assert got == {"b": 6.0, "c": 10.0, "d": 8}  # el más antiguo (a: 2,5 s) se retiró

    run(go())


# ------------------------------------------------------------------ alturas y clics


def test_alturas_y_posiciones_estables_durante_la_ejecucion_y_al_enfocar(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\nselect 2;")
            names = ["#status", "#ctxbar", "#res-info", "#results", "#data-panel", "#editors"]

            def regions():
                out = {n: app.query_one(n).region for n in names}
                out["ed"] = ed.region
                out["tabs"] = app.editors.query_one(Tabs).region
                return out

            base = regions()
            now = clock(app)
            s.release.clear()
            s.hold_at = 1
            await pilot.press("f6")
            await wait_for(lambda: ed.marks.animated, pilot)
            for i in range(12):
                now[0] += 0.7
                app.anim_tick()
                await pilot.pause()
                if i == 4:
                    app.query_one("#tree").focus()
                if i == 8:
                    ed.focus()
                assert regions() == base, i
            s.release.set()
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            await wait_for(lambda: app._anim is None, pilot)
            assert regions() == base
            assert isinstance(app.query_one("#res-info"), Static)

    run(go())


def test_clics_reales_en_el_editor_mueven_el_resalte_y_ejecutan_la_sentencia_del_clic(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, s = await prep(app, pilot, "select 1;\nselect 2;\nselect 3;")
            gw = ed.gutter_width
            await pilot.click(ed, offset=(1 + gw + 3, 2))
            await wait_for(lambda: ed.target is not None and ed.target.first == 1, pilot)
            assert "Ejecutará: línea 2" in str(app.query_one("#status").render())
            await pilot.press("f5")
            await settle(app, pilot)
            await wait_for(lambda: app.run_state is None, pilot)
            await settle(app, pilot)
            assert [x.text for x in s.run_calls[-1].plan.statements] == ["select 2"]
            assert margin(ed, 1) == "✓" and margin(ed, 0) != "✓"
            await pilot.click(ed, offset=(1 + gw + 3, 3))
            await wait_for(lambda: ed.target is not None and ed.target.first == 2, pilot)

    run(go())


def test_escribir_no_apaga_el_resalte_ni_lo_deja_desfasado(tmp_path):
    """Regresión: cada tecla ponía `target=None` y el resalte parpadeaba 150 ms después."""

    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, _ = await prep(app, pilot, "select 1;\nselect 2;")
            ed.move_cursor((1, 3))
            await wait_for(lambda: ed.target is not None and ed.target.first == 1, pilot)
            visto = []
            for ch in "abc":
                await pilot.press(ch)
                visto.append(ed.target)
            assert all(t is not None for t in visto)  # nunca se apaga mientras se teclea
            ed.move_cursor((0, 9))
            await pilot.press("enter")
            assert ed.target is not None and ed.target.first == 2  # se desplaza con la línea nueva

    run(go())


def test_por_defecto_solo_se_marca_la_linea_del_cursor_y_el_resalte_se_activa_a_pedido(tmp_path):
    async def go():
        app = app_with(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            ed, _ = await prep(app, pilot, "-- nota\nselect 1;\n\nselect 2;")
            ed.move_cursor((3, 2))
            await wait_for(lambda: ed.target is not None, pilot)
            assert not app.statement_highlight
            assert not ed.marks.tinted_rows()  # sin fondo de sentencia (ni comentario ni SELECT)
            body = row_bgs(ed, 1)[0]
            app.action_toggle_statement_highlight()
            await pilot.pause()
            assert app.statement_highlight and row_bgs(ed, 3)[0] != body

    run(go())
