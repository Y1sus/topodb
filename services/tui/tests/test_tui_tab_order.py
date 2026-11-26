# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Reordenar pestañas de consola y de datos sin perder su contenido, y que el orden se recuerde.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_tui.app import GLOBAL_ACTIONS
from tdb_tui.keymap import KEYMAP, SELECT_ACTIONS
from textual._xterm_parser import XTermParser
from textual.widgets import TabPane
from textual.widgets._tabs import Underline
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, settle_data, wait_for


def order(app) -> list[str]:
    bar = [t.id.removeprefix("--content-tab-") for t in app.editors.query("ContentTab")]
    panes = [p.id for p in app.editors.query(TabPane)]
    assert bar == panes  # la barra y los contenidos cuentan lo mismo
    return panes


def test_mover_consolas_conserva_texto_y_deshacer_y_se_recuerda(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        app.state_delay, app.state_poll = 0.05, 0.02
        async with app.run_test(size=SIZE) as pilot:
            await wait_for(lambda: app.state_saved is not None, pilot)
            first = await open_conn(app, pilot, "loc", "uno")
            await app.action_new_tab("dos", "loc")
            third = await app.action_new_tab("tres", "loc")
            third.focus()
            await pilot.press("end", "x")
            await pilot.press("alt+ctrl+shift+left", "alt+ctrl+shift+left")
            await settle(app, pilot)
            assert order(app) == ["tab-3", "tab-1", "tab-2"] and app.editors.active == "tab-3"
            assert app.active_editor() is third and third.text == "tresx"
            third.focus()
            await pilot.press("ctrl+z")
            assert third.text == "tres" and first.text == "uno"
            underline = app.editors.query_one(Underline)
            tab = app.editors.get_tab("tab-3")

            def under_tab() -> bool:
                start = underline.highlight_start + underline.region.x
                return abs(start - tab.region.x) <= 2

            await wait_for(under_tab, pilot)
            await pilot.press("alt+ctrl+shift+left")
            assert any("extremo" in m for m in notices(app))
            await pilot.press("alt+ctrl+right")
            await settle(app, pilot)
            assert app.editors.active == "tab-1"  # el ciclo sigue el orden nuevo
            await pilot.press("ctrl+q")
        again = make_app(tmp_path, FakeFactory())
        async with again.run_test(size=SIZE) as pilot:
            await settle(again, pilot)
            assert [ed.text for ed in again._editors()] == ["tres", "uno", "dos"]

    run(go())


def test_con_el_foco_en_los_datos_se_mueve_la_pestana_de_datos(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            for table in ("users", "orders"):
                app.open_table("loc", "app", table, False)
                await settle_data(app, pilot)
            panel = app.data_panel
            panel.grid.focus()
            await pilot.press("alt+ctrl+shift+left")
            await pilot.pause()
            assert [t.table for t in panel.tabs] == ["orders", "users"] and panel.active == 0
            assert order(app) == ["tab-1"]

    run(go())


def test_las_teclas_de_las_cuadriculas_no_son_atajos_globales():
    assert not set(SELECT_ACTIONS) & set(GLOBAL_ACTIONS)


def test_las_pestanas_se_manejan_con_las_flechas_que_envia_la_terminal():
    sent = {  # secuencias xterm de ctrl+alt+flecha y ctrl+alt+shift+flecha
        "prev_tab": "\x1b[1;7D",
        "next_tab": "\x1b[1;7C",
        "move_tab_left": "\x1b[1;8D",
        "move_tab_right": "\x1b[1;8C",
    }
    for action, sequence in sent.items():
        keys = [e.key for e in XTermParser().feed(sequence) if hasattr(e, "key")]
        assert list(KEYMAP[action]) == keys, action
    assert not [k for keys in KEYMAP.values() for k in keys if "page" in k]
