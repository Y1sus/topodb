# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas indispensables: ⚠ por advertencias, saltos y detalle de marca, avisos configurables,
# importar de DataGrip, cancelar el envío de ediciones y pendientes persistentes.
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fake_session import FakeFactory
from tdb_config import ConfigError, load
from tdb_session.api import OnFailure
from tdb_tui import pending_state as PS
from tdb_tui import theme as T
from tdb_tui import toasts
from tdb_tui.edit_model import EditBuffer
from tdb_tui.edit_screens import PreviewEditsModal
from tdb_tui.import_screen import ImportModal
from tdb_tui.mark_detail import MarkDetailModal
from tdb_tui.marks import MarkState
from textual.widgets import Input, Static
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
    wait_for,
    wait_screen,
    write_config,
)

VALID = {"mocha", "latte"}


# ------------------------------------------------------------------ ⚠, saltos y detalle de marca


def app_marks(tmp_path, **opts):
    return make_app(tmp_path, FakeFactory(session_opts={"real_parse": True, **opts}))


async def run_script(app, pilot, script):
    ed = await open_conn(app, pilot, "loc", script)
    ed.focus()
    app.on_failure = OnFailure.CONTINUE
    await pilot.press("f6")
    await settle(app, pilot)
    await wait_for(lambda: app.run_state is None, pilot)
    await settle(app, pilot)
    return ed


SCRIPT = (
    "select 1;\nselect bad;\nselect 3;\ninsert into t values (1);\nupdate t set a=1;\nselect 6;"
)


def test_advertencias_marcan_warn_con_la_primera_en_la_linea_y_todas_en_el_detalle(tmp_path):
    async def go():
        app = app_marks(tmp_path, fail_on="bad", warn_on="insert", zero_on="a=1")
        async with app.run_test(size=SIZE) as pilot:
            ed = await run_script(app, pilot, SCRIPT)
            states = [ed.marks.first_rows()[r].state for r in range(6)]
            assert states == [MarkState.OK, MarkState.ERROR, MarkState.OK] + [
                MarkState.WARN,
                MarkState.WARN,
                MarkState.OK,
            ]
            line = ed.render_line(3).text
            assert "Data truncated for column 'a'" in line and "(+1 más)" in line
            assert "0 filas afectadas" in ed.render_line(4).text  # el UPDATE de 0 filas sigue ⚠
            mark = ed.marks.first_rows()[3]
            assert "Out of range" in mark.describe(app.now())
            assert mark.warnings == ("Data truncated for column 'a'", "Out of range")
            assert any("2 advertencia(s) del servidor en 1 sentencia(s)" in n for n in notices(app))

    run(go())


def test_saltar_entre_marcas_es_ciclico_y_solo_con_el_foco_en_el_editor(tmp_path):
    async def go():
        app = app_marks(tmp_path, fail_on="bad", warn_on="insert", zero_on="a=1")
        async with app.run_test(size=SIZE) as pilot:
            ed = await run_script(app, pilot, SCRIPT)
            ed.move_cursor((0, 0))
            seen = []
            for key in ("alt+n", "alt+n", "alt+n", "alt+n", "alt+p", "alt+p"):
                await pilot.press(key)
                await pilot.pause()
                seen.append(ed.cursor_location[0])
            assert seen == [1, 3, 4, 1, 4, 3]  # siguiente, siguiente, siguiente, vuelta, atrás
            assert ed.text == SCRIPT  # alt+n y alt+p no escriben
            app.ctree.focus()
            await pilot.press("alt+n")
            await pilot.pause()
            assert ed.cursor_location[0] == 3  # sin el foco en el editor no hace nada

    run(go())


def test_detalle_de_la_marca_con_alt_i_muestra_todo_y_copia(tmp_path):
    async def go():
        app = app_marks(tmp_path, fail_on="bad", warn_on="insert")
        async with app.run_test(size=SIZE) as pilot:
            ed = await run_script(app, pilot, SCRIPT)
            ed.move_cursor((3, 0))
            await pilot.press("alt+i")
            modal = await wait_screen(app, pilot, MarkDetailModal)
            text = str(modal.query_one("#md-text", Static).render())
            for part in ("Advertencias (2)", "Out of range", "Filas afectadas: 1", "Tiempo:"):
                assert part in text
            assert "Conexión y base: Local MySQL" in text
            await click_when_idle(app, pilot, "#md-copy")
            assert "Out of range" in app.clipboard
            await pilot.press("escape")
            await settle(app, pilot)
            ed.move_cursor((1, 0))
            await pilot.press("alt+i")
            modal = await wait_screen(app, pilot, MarkDetailModal)
            assert "Mensaje del servidor: boom: error simulado" in modal.text

    run(go())


# ------------------------------------------------------------------ avisos configurables


def test_avisos_configurables_validos_y_rangos():
    text = (
        "[notifications]\ntimeout_info = 4\ntimeout_warning = 12.5\ntimeout_error = 30\n"
        'position = "top-left"\n'
    )
    _, _, cfg = T.parse_theme_full(text, VALID)
    assert cfg.position == "top-left" and cfg.timeout_of("warning") == 12.5
    assert cfg.timeout_of("error") == 30.0 and T.NotifyConfig().timeout_of("error") is None
    assert toasts.timeout_for("error", 10, None) == 10 and toasts.timeout_for("error", 10, 3) == 3
    assert toasts.rack_layout("top-right")[:3] == ("top", "right", "top")
    for bad in (
        "timeout_info = 0",
        "timeout_warning = 61",
        "timeout_error = true",
        'timeout_error = "5"',
        'position = "centro"',
    ):
        with pytest.raises(ConfigError, match="notifications"):
            T.parse_theme_full(f"[notifications]\n{bad}\n", VALID)


def app_theme(tmp_path, text):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text(text)
    return make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})


def test_la_configuracion_invalida_cae_a_defaults_con_aviso_y_la_valida_se_aplica(tmp_path):
    async def go():
        app = app_theme(tmp_path, "[notifications]\ntimeout_warning = 99\n")
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.theme_state.notifications == T.NotifyConfig() and not app.theme_state.ok
            assert any("timeout_warning" in n for n in notices(app, "error"))
            app.notify("w", severity="warning")
            await pilot.pause()
            assert {n.message: n.timeout for n in app._notifications}["w"] == 6.0

    run(go())

    async def go2():
        text = '[notifications]\ntimeout_warning = 20\nposition = "top-left"\n'
        app = app_theme(tmp_path / "ok", text)
        async with app.run_test(size=SIZE, notifications=True) as pilot:
            await pilot.pause()
            app.notify("w", severity="warning")
            await pilot.pause()
            await pilot.pause()
            assert {n.message: n.timeout for n in app._notifications}["w"] == 20.0
            rack = app.screen.query_one("#textual-toastrack")
            assert rack.styles.dock == "top" and rack.styles.align_horizontal == "left"
            assert rack.styles.align_vertical == "top"

    run(go2())


# ------------------------------------------------------------------ importar de DataGrip


def idea_dir(root: Path, group: str = "Production") -> Path:
    """.idea sintético: dos conexiones válidas (una con grupo) y una con driver desconocido."""
    idea = root / "proj" / ".idea"
    idea.mkdir(parents=True)
    ds, local = "", ""
    for i, (name, grp, driver, url) in enumerate(
        [
            ("Sint Local", "Local", "mysql.8", "jdbc:mysql://localhost:3306"),
            ("Sint PG", group, "postgresql", "jdbc:postgresql://localhost:5432/postgres"),
            ("Sint Raro", "Local", "driver.raro", "jdbc:raro://localhost/x"),
        ]
    ):
        ds += (
            f'<data-source source="LOCAL" name="{name}" group="{grp}" '
            f'uuid="00000000-0000-0000-0000-00000000000{i}"><driver-ref>{driver}</driver-ref>'
            f"<jdbc-driver>x.Driver</jdbc-driver><jdbc-url>{url}</jdbc-url></data-source>"
        )
        local += (
            f'<data-source name="{name}" uuid="00000000-0000-0000-0000-00000000000{i}">'
            "<user-name>sint</user-name></data-source>"
        )
    head = '<?xml version="1.0" encoding="UTF-8"?><project version="4"><component name="x">'
    (idea / "dataSources.xml").write_text(f"{head}{ds}</component></project>")
    (idea / "dataSources.local.xml").write_text(f"{head}{local}</component></project>")
    return idea


def test_importar_datagrip_ensayo_no_escribe_y_aplicar_agrega_con_bak(tmp_path):
    async def go():
        idea = idea_dir(tmp_path)
        app = make_app(tmp_path, FakeFactory())
        before = (app.config_path / "connections.toml").read_bytes()
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.action_connections()
            await pilot.pause()
            await click_when_idle(app, pilot, "#cm-import")
            modal = await wait_screen(app, pilot, ImportModal)
            assert modal.query_one("#im-apply").disabled
            await click_when_idle(app, pilot, "#im-dry")  # ruta vacía
            assert "no es una carpeta" in str(modal.query_one("#im-result").render())
            modal.query_one("#im-path", Input).value = str(idea)
            await pilot.pause()
            await click_when_idle(app, pilot, "#im-dry")
            await wait_for(lambda: modal.result is not None, pilot)
            text = str(modal.query_one("#im-result").render())
            assert "Conexiones encontradas: 2" in text and "Omitidas: 1" in text
            assert "Local (1)" in text and "Production (1)" in text and "Sint Raro" in text
            assert (app.config_path / "connections.toml").read_bytes() == before  # ensayo
            assert not modal.query_one("#im-apply").disabled
            await click_when_idle(app, pilot, "#im-apply")
            from tdb_tui.screens import ChoiceModal  # noqa: PLC0415

            await wait_screen(app, pilot, ChoiceModal)
            await click_when_idle(app, pilot, "#yes")
            await wait_for(lambda: not modal.is_attached, pilot)
            await settle(app, pilot)
            names = {c.name for c in app.config.connections}
            assert {"Sint Local", "Sint PG", "Local MySQL"} <= names
            assert {c.name for c in load(app.config_path / "connections.toml").connections} == names
            assert list(app.config_path.glob("connections.toml.bak*"))
            assert any("Importación aplicada: 2 nueva(s)" in n for n in notices(app))
            assert not any("secret" in n.lower() for n in notices(app))

    run(go())


def test_importar_grupo_sin_politica_avisa_y_no_deja_aplicar(tmp_path):
    async def go():
        idea = idea_dir(tmp_path, group="Develop")
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.show_import_info()
            modal = await wait_screen(app, pilot, ImportModal)
            modal.query_one("#im-path", Input).value = str(idea)
            await click_when_idle(app, pilot, "#im-dry")
            await wait_for(lambda: modal.result is not None, pilot)
            assert "faltan estas políticas" in str(modal.query_one("#im-result").render())
            assert modal.query_one("#im-apply").disabled

    run(go())


def test_importar_con_ruta_inexistente_avisa_sin_traceback(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.show_import_info()
            modal = await wait_screen(app, pilot, ImportModal)
            modal.query_one("#im-path", Input).value = str(tmp_path)  # carpeta sin XML
            await click_when_idle(app, pilot, "#im-dry")
            await wait_for(
                lambda: (
                    not modal.busy
                    and "No se pudo leer" in str(modal.query_one("#im-result").render())
                ),
                pilot,
            )
            assert "Traceback" not in str(modal.query_one("#im-result").render())
            assert modal.query_one("#im-apply").disabled and notices(app, "error")

    run(go())


# ------------------------------------------------------------------ cancelar edición y pendientes


def mk(tmp_path, **opts):
    return make_app(tmp_path, FakeFactory(session_opts={"rows": 5, **opts}))


async def open_users(app, pilot):
    from tdb_tui.schema_tree import ConnectionTree  # noqa: PLC0415
    from tui_helpers import tree_find  # noqa: PLC0415

    await open_conn(app, pilot, "loc")
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    node = tree_find(tree, "users")
    await pilot.click(ConnectionTree, offset=(10, node.line), times=2)
    await settle_data(app, pilot)
    await pilot.pause()
    return app.data_panel, app.sessions["loc"]


def users_info(s):
    from tdb_contracts import ColumnSchema, TableSchema  # noqa: PLC0415

    s.infos["users"] = TableSchema(
        "users", (ColumnSchema("id", "int", False), ColumnSchema("name", "text")), ("id",)
    )


def test_esc_cancela_el_envio_conserva_los_pendientes_y_despues_no_hace_nada(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            users_info(app.sessions["loc"])
            panel, s = await open_users(app, pilot)
            panel.current.edits.updates[0] = {"name": "x"}
            panel.render_rows()
            s.edit_gate.clear()
            panel.grid.focus()
            await pilot.press("ctrl+s")
            await wait_screen(app, pilot, PreviewEditsModal)
            await click_when_idle(app, pilot, "#send")
            await wait_for(lambda: panel.current.applying, pilot)
            await pilot.press("escape")
            await wait_for(lambda: not panel.current.applying, pilot)
            await settle(app, pilot)
            assert s.edits_applied == [] and panel.current.edits.count == 1
            assert any("Ediciones canceladas, nada se aplicó" in n for n in notices(app, "warning"))
            n_calls = list(s.calls).count("cancel")
            await pilot.press("escape")  # ya terminó: no hay nada que cancelar
            await pilot.pause()
            assert list(s.calls).count("cancel") == n_calls

    run(go())


def rows_and_cols():
    return ["id", "name"], [(1, "a"), (2, "b"), (3, "c")]


def test_pendientes_ida_y_vuelta_y_descarte_por_fila_o_valor_cambiado():
    cols, rows = rows_and_cols()
    buf = EditBuffer()
    buf.updates = {0: {"name": "nuevo"}, 1: {"name": None}, 2: {"name": "z"}}
    buf.deletes = {2}
    buf.updates.pop(2)
    buf.inserts = [{"id": 9, "name": "ñ"}]
    raw = PS.dump_pending(buf, ("id",), cols, rows)
    assert json.loads(raw)["i"] == [{"id": 9, "name": "ñ"}]
    again, dropped = PS.restore_pending(raw, ("id",), cols, rows)
    assert dropped == 0 and again.updates == buf.updates and again.deletes == {2}
    assert again.inserts == buf.inserts
    moved = [(2, "b"), (1, "OTRO"), (7, "q")]  # id 1 cambió de valor y id 3 ya no existe
    again, dropped = PS.restore_pending(raw, ("id",), cols, moved)
    assert dropped == 2 and again.updates == {0: {"name": None}} and again.deletes == set()
    assert again.inserts == buf.inserts
    assert PS.restore_pending("{roto", ("id",), cols, rows)[1] == -1
    assert PS.dump_pending(EditBuffer(), ("id",), cols, rows) == ""


@pytest.mark.parametrize("rows2", gate_sample([5, 0], 2))
def test_pendientes_persisten_se_reaplican_y_se_descartan_si_la_fila_ya_no_existe(tmp_path, rows2):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await wait_for(lambda: app.state_saved is not None, pilot)
            await open_conn(app, pilot, "loc")
            users_info(app.sessions["loc"])
            panel, _ = await open_users(app, pilot)
            panel.current.edits.updates[0] = {"name": "cambiado"}
            panel.current.edits.inserts.append({"name": "nueva"})
            app.save_state_now()
        raw = (tmp_path / "state" / "session.toml").read_text(encoding="utf-8")
        assert "pending" in raw and "cambiado" in raw

        app2 = mk(tmp_path, rows=rows2)
        async with app2.run_test(size=SIZE) as pilot:
            await settle(app2, pilot)
            tab = app2.data_panel.current
            assert tab.stub and tab.edits.empty and tab.restored_pending
            await open_conn(app2, pilot, "loc")  # conectar no carga la tabla ni aplica nada
            users_info(app2.sessions["loc"])
            assert tab.stub and tab.edits.empty
            await pilot.click("#d-table", offset=(4, 1))
            await settle_data(app2, pilot)
            await wait_for(lambda: tab.loaded and not tab.restored_pending, pilot)
            if rows2:
                assert tab.edits.updates == {0: {"name": "cambiado"}} and tab.edits.inserts
                assert any("2 cambios pendientes recuperados" in n for n in notices(app2))
            else:  # la fila ya no existe: la edición se descarta con aviso, la fila nueva queda
                assert tab.edits.updates == {} and len(tab.edits.inserts) == 1
                assert any("Se descartaron cambios pendientes" in n for n in notices(app2))

    run(go())


def test_pendientes_de_produccion_no_se_guardan(tmp_path):
    async def go():
        app = mk(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod")
            from tdb_tui.data_model import TableTab  # noqa: PLC0415

            tab = TableTab("prod", "ventas", "t", "Prod PG", loaded=True)
            tab.columns = ()
            tab.edits.inserts.append({"x": 1})
            assert app._pending_of(tab) == ""

    run(go())
