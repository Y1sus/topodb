# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de P3: session.toml (ida y vuelta, corrupción, producción, restore=false, «Cargar datos»).
from __future__ import annotations

import pytest
from fake_session import FakeFactory
from tdb_tui import session_state as S
from tdb_tui import theme as T
from tdb_tui.data_model import TableTab
from tdb_tui.schema_tree import ConnectionTree
from tdb_tui.screens import ChoiceModal
from textual.widgets import TabPane
from tui_helpers import (
    SIZE,
    click_when_idle,
    gate_sample,
    make_app,
    notices,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
    wait_screen,
)

NASTY = 'a"b\\c """q""" \n\tz\x7f 😀 ñ'


def fast(app):
    app.state_delay, app.state_poll = 0.05, 0.02
    return app


async def armed(app, pilot):
    await wait_for(lambda: app.state_saved is not None, pilot)


def state_file(tmp_path):
    return tmp_path / "state" / "session.toml"


def consoles(app):
    return [p.query_one("SqlEditor") for p in app.editors.query(TabPane)]


def write_state(tmp_path, state):
    path = state_file(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(S.dump_state(state), encoding="utf-8")
    return path


# ------------------------------------------------------------------- puro


def test_toml_ida_y_vuelta_con_caracteres_dificiles():
    state = S.SessionState(
        expanded=(("folder:Local", "conn:loc"), ("folder:Local", "conn:loc", "db:app")),
        has_tree=True,
        selected=("folder:Local", "conn:loc"),
        consoles=(S.ConsoleState("loc", NASTY, 1, 3, "app"), S.ConsoleState(None, "")),
        active_console=1,
        data_tabs=(S.DataTabState("loc", "users", "app", False, 'a = "x"', "id DESC", 2, 100),),
        data_visible=True,
    )
    assert S.parse_state(S.dump_state(state)) == state


@pytest.mark.parametrize(
    "text",
    ["[", "version = 2\n", "version = 1\n[[consoles]]\nrow = 'x'\n", "version = 1\ntree = 3\n"],
)
def test_archivo_invalido_o_de_otra_version_cae_a_limpio(tmp_path, text):
    path = tmp_path / "session.toml"
    path.write_text(text, encoding="utf-8")
    state, error = S.load_state(path)
    assert state.empty and error and "session.toml" in error


def test_theme_acepta_restore_y_rechaza_tipos_malos():
    valid = {T.DEFAULT_THEME}
    *_, restore, prod = T.parse_theme_all(
        "restore = false\nrestore_production_text = true\n", valid
    )
    assert (restore, prod) == (False, True)
    with pytest.raises(T.ConfigError):
        T.parse_theme_all('restore = "no"\n', valid)


# ------------------------------------------------------------ ida y vuelta


def test_arbol_consolas_y_tablas_vuelven_y_nada_se_conecta_solo(tmp_path):
    async def go():
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await armed(app, pilot)
            await open_conn(app, pilot, "loc")
            tree_find(app.query_one(ConnectionTree), "app").expand()
            await settle(app, pilot)
            app.sessions["loc"].use_database("other")
            app.open_table("loc", "app", "users", False)
            await settle_data(app, pilot)
            tab = app.data_panel.current
            tab.where, tab.order_by, tab.page_size, tab.page = "id > 1", "id DESC", 100, 2
            first = consoles(app)[0]
            first.text = "select 1;"
            first.move_cursor((0, 4))
            await app.action_new_tab("select 2;", "loc")
            ed = await app.action_new_tab(NASTY, "loc")
            ed.move_cursor((1, 2))
            await settle(app, pilot)
            app.editors.active = "tab-2"
            await settle(app, pilot)
            assert app.editors.active == "tab-2"
            await pilot.press("ctrl+q")
        assert state_file(tmp_path).stat().st_mode & 0o777 == 0o600

        f2 = FakeFactory()
        app2 = fast(make_app(tmp_path, f2))
        async with app2.run_test(size=SIZE) as pilot:
            await settle(app2, pilot)
            eds = consoles(app2)
            assert [e.text for e in eds] == ["select 1;", "select 2;", NASTY]
            assert eds[0].cursor_location == (0, 4) and eds[2].cursor_location == (1, 2)
            assert app2.active_editor() is eds[1] and not eds[0].modified
            assert all(e.conn_id == "loc" for e in eds) and f2.calls == []
            assert app2.database_of("loc") == "other" and "loc" not in app2.sessions
            stub = app2.data_panel.current
            assert (
                stub.stub
                and not stub.loaded
                and (stub.where, stub.order_by)
                == (
                    "id > 1",
                    "id DESC",
                )
            )
            assert (stub.page, stub.page_size, stub.table) == (2, 100, "users")
            assert all(not e.marks.marks for e in eds)
            app2.action_execute()  # usar la consola conecta primero y luego ejecuta
            await settle(app2, pilot)
            assert [c["id"] for c in f2.calls] == ["loc"]
            sess = f2.sessions["loc"]
            assert sess.database == "other" and "select 2;" in " ".join(sess.executed)
            assert tree_find(app2.query_one(ConnectionTree), "app").is_expanded
            assert not app2.data_panel.current.loaded

    run(go())


def test_cargar_datos_con_clic_conecta_y_carga(tmp_path):
    async def go():
        tabs = (S.DataTabState("loc", "users", "app", False, "id > 1", "", 0, 100),)
        write_state(tmp_path, S.SessionState(has_tree=True, data_tabs=tabs, data_visible=True))
        f = FakeFactory(session_opts={"rows": 30})
        app = fast(make_app(tmp_path, f))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            tab = app.data_panel.current
            assert tab.stub and f.calls == [] and "Cargar datos" in tab.status()
            await pilot.click("#d-table", offset=(4, 1))
            await settle_data(app, pilot)
            assert [c["id"] for c in f.calls] == ["loc"]
            assert not tab.stub and tab.loaded and len(tab.rows) == 30

    run(go())


# ---------------------------------------------------------------- defensas


@pytest.mark.parametrize("text", ["esto no es toml [", "version = 2\ntree = {}\n"])
def test_corrupto_o_version_futura_abre_limpio_y_no_se_pisa(tmp_path, text):
    async def go():
        path = state_file(tmp_path)
        path.parent.mkdir(parents=True)
        path.write_bytes(text.encode())
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            assert any("ilegible" in m for m in notices(app, "warning"))
            assert len(consoles(app)) == 1 and not app.data_panel.tabs
            await armed(app, pilot)
            await pilot.pause(0.2)
            await pilot.press("ctrl+q")
        assert path.read_bytes() == text.encode()

    run(go())


@pytest.mark.parametrize("keep", [False, True])
def test_produccion_no_guarda_el_texto_salvo_que_se_pida(tmp_path, keep):
    async def go():
        cfg = tmp_path / "cfg"
        app = fast(make_app(tmp_path, FakeFactory()))
        if keep:
            cfg.mkdir(parents=True, exist_ok=True)
            (cfg / "theme.toml").write_text("restore_production_text = true\n", encoding="utf-8")
        async with app.run_test(size=SIZE) as pilot:
            await armed(app, pilot)
            first = consoles(app)[0]
            first.text = "select visible_loc;"
            await app.action_new_tab("select SECRETO_PROD;", "prod")
            app.save_state_now()
        raw = state_file(tmp_path).read_text(encoding="utf-8")
        assert "visible_loc" in raw
        assert ("SECRETO_PROD" in raw) is keep
        app2 = fast(make_app(tmp_path, FakeFactory()))
        async with app2.run_test(size=SIZE) as pilot:
            await settle(app2, pilot)
            prod = next(e for e in consoles(app2) if e.conn_id == "prod")
            assert prod.text == ("select SECRETO_PROD;" if keep else "")

    run(go())


def test_restore_false_ni_guarda_ni_restaura(tmp_path):
    async def go():
        tabs = (S.ConsoleState("loc", "select guardado;"),)
        path = write_state(tmp_path, S.SessionState(has_tree=True, consoles=tabs))
        before = path.read_bytes()
        cfg = tmp_path / "cfg"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "theme.toml").write_text("restore = false\n", encoding="utf-8")
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            assert consoles(app)[0].text == ""
            consoles(app)[0].text = "select nuevo;"
            await pilot.pause(0.2)
            app.save_state_now()
        assert path.read_bytes() == before and app.state_writes == 0

    run(go())


@pytest.mark.parametrize(
    ("text", "restore", "unknown"),
    [
        ("restore = fal", False, True),  # TOML roto: no se sabe, falla cerrado
        ("restore = false\nbogus = 1\n", False, False),
        ("[notifications]\nrestore = false\n", False, True),
        ('restore = "no"\n', False, True),
        ('theme = "no-existe"\n', True, False),
    ],
)
def test_theme_invalido_no_reactiva_restore(tmp_path, text, restore, unknown):
    (tmp_path / "theme.toml").write_text(text, encoding="utf-8")
    state = T.read_theme_file(tmp_path, ["catppuccin-mocha"], {})
    assert not state.ok and (state.restore, state.restore_unknown) == (restore, unknown)


def test_theme_roto_ni_restaura_ni_guarda_y_avisa(tmp_path):
    async def go():
        tabs = (S.ConsoleState("loc", "select guardado;"),)
        path = write_state(tmp_path, S.SessionState(has_tree=True, consoles=tabs))
        before = path.read_bytes()
        cfg = tmp_path / "cfg"
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "theme.toml").write_text("restore = false\n[roto", encoding="utf-8")
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            assert consoles(app)[0].text == ""
            assert any("no se restaura ni se guarda" in m for m in notices(app, "warning"))
            consoles(app)[0].text = "select nuevo;"
            await pilot.pause(0.2)
            await pilot.press("ctrl+q")
        assert path.read_bytes() == before and app.state_writes == 0

    run(go())


@pytest.mark.parametrize("case", gate_sample(["restore_false", "produccion", "guardado"], 3))
def test_salir_pregunta_solo_si_los_pendientes_se_perderian(tmp_path, case):
    async def go():
        if case == "restore_false":
            cfg = tmp_path / "cfg"
            cfg.mkdir(parents=True, exist_ok=True)
            (cfg / "theme.toml").write_text("restore = false\n", encoding="utf-8")
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            conn = "prod" if case == "produccion" else "loc"
            tab = TableTab(conn, "app", "users", conn, loaded=True)
            if case == "guardado":
                tab.loaded, tab.stub, tab.restored_pending = False, True, '{"i": [{"id": 1}]}'
            else:
                tab.edits.inserts.append({"id": 1})
            app.data_panel.add_tab(tab)
            await pilot.pause()
            await pilot.press("ctrl+q")
            await pilot.pause()
            if case == "guardado":
                assert app._quitting
                return
            modal = await wait_screen(app, pilot, ChoiceModal, "#yes")
            assert "cambios pendientes" in modal._message and not app._quitting
            await pilot.press("escape")
            await settle(app, pilot)
            assert not app._quitting and tab.edits.inserts

    run(go())


def test_cerrar_una_pestana_restaurada_sin_cargar_pide_confirmacion(tmp_path):
    async def go():
        pending = '{"i": [{"id": 1}]}'
        tabs = (S.DataTabState("loc", "users", "app", pending=pending),)
        write_state(tmp_path, S.SessionState(has_tree=True, data_tabs=tabs, data_visible=True))
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            app.data_panel.grid.focus()
            await pilot.press("ctrl+w")
            modal = await wait_screen(app, pilot, ChoiceModal, "#yes")
            assert "pendientes guardados" in modal._message
            await pilot.press("escape")
            await settle(app, pilot)
            assert app.data_panel.current.restored_pending == pending
            await pilot.press("ctrl+w")
            await wait_screen(app, pilot, ChoiceModal, "#yes")
            await click_when_idle(app, pilot, "#yes")
            await settle(app, pilot)
            assert not app.data_panel.tabs

    run(go())


def test_conexion_eliminada_se_omite_con_un_aviso(tmp_path):
    async def go():
        write_state(
            tmp_path,
            S.SessionState(
                expanded=(("folder:Local", "conn:fantasma"),),
                has_tree=True,
                consoles=(S.ConsoleState("fantasma", "x"), S.ConsoleState("loc", "select 7;")),
                data_tabs=(S.DataTabState("fantasma", "t"),),
            ),
        )
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            assert [e.text for e in consoles(app)] == ["select 7;"] and not app.data_panel.tabs
            assert any("omitieron 2" in m for m in notices(app, "warning"))

    run(go())


def test_olvidar_borra_el_archivo_y_deja_de_guardar(tmp_path):
    async def go():
        path = write_state(tmp_path, S.SessionState(has_tree=True))
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await armed(app, pilot)
            app.action_forget_state()
            consoles(app)[0].text = "otro;"
            await pilot.pause(0.2)
            app.save_state_now()
        assert not path.exists()

    run(go())


def test_sighup_guarda_antes_de_salir(tmp_path):
    async def go():
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await armed(app, pilot)
            consoles(app)[0].text = "select hup;"
            app.exit = lambda *a, **k: None
            app.on_hangup()
        assert "select hup;" in state_file(tmp_path).read_text(encoding="utf-8")

    run(go())


def test_base_guardada_inexistente_avisa_y_deja_la_de_la_conexion(tmp_path):
    async def go():
        write_state(
            tmp_path,
            S.SessionState(has_tree=True, consoles=(S.ConsoleState("prod", "", 0, 0, "nope"),)),
        )
        app = fast(make_app(tmp_path, FakeFactory()))
        async with app.run_test(size=SIZE) as pilot:
            await settle(app, pilot)
            assert app.database_of("prod") == "nope"
            app.connect("prod")
            await settle(app, pilot)
            assert app.database_of("prod") == "ventas"
            assert any("«nope»" in m for m in notices(app, "warning"))

    run(go())
