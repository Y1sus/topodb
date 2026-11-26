# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Gestor de conexiones de la tui (P6): crear, editar, duplicar, eliminar, probar y ambientes.
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fake_session import FakeFactory
from tdb_config import connections_path, load, load_policies, policies_path
from tdb_session import TestResult
from tdb_tui import conn_ops
from tdb_tui.conn_form import ConnectionForm
from tdb_tui.conn_manager import (
    ConnectionManager,
    DeleteModal,
    EnvironmentsModal,
    PromptModal,
)
from tdb_tui.conn_model import (
    ConnForm,
    EnvRequest,
    Refs,
    proxy_ref_for,
    secret_ref_for,
    validate_form,
)
from tdb_tui.schema_tree import NodeData
from tdb_tui.screens import ChoiceModal, PasswordModal
from textual.widgets import Button, Checkbox, Input, RadioButton, Select, Static
from tui_helpers import (
    SIZE,
    click_when_idle,
    make_app,
    menu_choose_click,
    notices,
    open_conn,
    run,
    settle,
    wait_screen,
    write_config,
)

PW = "s3cr3t-Pw!"
PROXY = """
schema_version = 6

[[environments]]
name = "local"
color = "#00aa00"
policy = "open"

[[connections]]
id = "uno"
name = "Uno"
engine = "mysql"
host = "10.0.0.1"
port = 3306
user = "app"
environment = "local"
secret_ref = "tdb/uno"

[connections.tunnel]
kind = "proxy"

[connections.tunnel.proxy]
host = "127.0.0.1"
port = 1080
user = "px"
secret_ref = "tdb/compartido-proxy"

[[connections]]
id = "dos"
name = "Dos"
engine = "mysql"
host = "10.0.0.2"
port = 3306
user = "app"
environment = "local"

[connections.tunnel]
kind = "proxy"

[connections.tunnel.proxy]
host = "127.0.0.1"
port = 1080
user = "px"
secret_ref = "tdb/compartido-proxy"
"""


@dataclass
class Keyring:
    stored: dict[str, str] = field(default_factory=dict)
    forgot: list[str] = field(default_factory=list)

    def store(self, ref: str, value: str) -> None:
        self.stored[ref] = value

    def forget(self, conn: Any) -> bool:
        self.forgot.append(conn.secret_ref.ref)
        return True


@dataclass
class FakeTester:
    result: TestResult | None = None
    error: Exception | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, conn, *, password, proxy_password, read_only):
        self.calls.append(
            {"id": conn.id, "password": password, "proxy": proxy_password, "read_only": read_only}
        )
        if self.error is not None:
            raise self.error
        return self.result or TestResult(True, "8.0.36", 12.0, "TLSv1.3, verify_full", None)


def build(tmp_path: Path, factory=None, tester=None, keyring=None, store=True, **kw):
    keyring = keyring or Keyring()
    tester = tester or FakeTester()
    app = make_app(
        tmp_path,
        factory or FakeFactory(),
        connection_tester=tester,
        store_password=keyring.store if store else None,
        forget_password=keyring.forget,
        **kw,
    )
    return app, keyring, tester


def cfg_dir(tmp_path: Path) -> Path:
    return tmp_path / "cfg"


def snapshot(directory: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}


def all_text(directory: Path, app) -> str:
    files = "\n".join(p.read_text(errors="replace") for p in directory.iterdir() if p.is_file())
    return files + "\n" + "\n".join(notices(app))


async def open_form(app, pilot, original=None):
    app.edit_connection(original) if original else app.new_connection()
    form = await wait_screen(app, pilot, ConnectionForm, "#f-name")
    return form


def put(form, **values: str) -> None:
    for key, value in values.items():
        form.query_one(f"#f-{key}", Input).value = value


# ------------------------------------------------------------- modelo y contratos


def test_la_validacion_asigna_cada_error_a_su_campo_y_nunca_incluye_contrasenas():
    ok = ConnForm(name="X", host="db.local", port="3306", user="u", environment="local")
    assert validate_form(ok, "x", Refs(), ["local"]) == {}
    bad = ConnForm(
        name="X",
        host="host malo!",
        port="abc",
        user="u",
        environment="otro",
        tunnel_kind="ssh",
        ssh_host="b",
        ssh_port="70000",
        tls_mode="verify_full",
        auth_source="admin",
    )
    errors = validate_form(bad, "x", Refs(), ["local"])
    assert {"host", "port", "environment", "ssh_port", "tls_ca"} <= set(errors)
    assert "auth_source" not in errors  # solo cuenta con MongoDB
    mongo = ConnForm(name="M", host="h", port="27017", user="u", environment="local")
    mongo.engine, mongo.auth_source = "mongodb", "bad source"
    assert "auth_source" in validate_form(mongo, "m", Refs(), ["local"])
    mysql = ConnForm(name="M", host="h", port="3306", user="u", environment="local")
    mysql.auth_source = "admin"
    assert validate_form(mysql, "m", Refs(), ["local"]) == {}


# ------------------------------------------------------------------ crear y probar


def test_crear_con_clics_reales_guarda_bak_llavero_y_no_filtra_la_contrasena(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await pilot.press("alt+c")
            await wait_screen(app, pilot, ConnectionManager, "#cm-tree")
            await pilot.click("#cm-new")
            form = await wait_screen(app, pilot, ConnectionForm, "#f-name")
            put(form, name="Dev Local", host="127.0.0.1", user="root")
            form.query_one("#f-environment", Select).value = "local"
            form.query_one("#f-password", Input).value = PW
            await pilot.pause()
            await pilot.click("#save")
            await settle(app, pilot)
            assert isinstance(app.screen, ConnectionManager)
            saved = {c.id: c for c in load(connections_path(cfg_dir(tmp_path))).connections}
            made = saved["dev-local"]
            assert (made.host, made.port, made.environment) == ("127.0.0.1", 3306, "local")
            assert made.secret_ref is not None and made.secret_ref.ref == "tdb/dev-local"
            assert keyring.stored == {"tdb/dev-local": PW}
            assert app.connection("dev-local") is not None
            assert (cfg_dir(tmp_path) / "connections.toml.bak").exists()
            assert PW not in all_text(cfg_dir(tmp_path), app)

    run(go())


def test_guardar_con_errores_no_escribe_y_muestra_el_error_junto_al_campo(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        before = snapshot(cfg_dir(tmp_path))
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot)
            put(form, name="Mala", host="host malo!", port="abc", user="u")
            await pilot.pause()
            await pilot.click("#save")
            await settle(app, pilot)
            assert isinstance(app.screen, ConnectionForm)
            assert "inválido" in str(form.query_one("#e-host", Static).render())
            assert "entero" in str(form.query_one("#e-port", Static).render())
            assert snapshot(cfg_dir(tmp_path)) == before
            assert keyring.stored == {}

    run(go())


def test_probar_conexion_feliz_y_con_error_sin_guardar_ni_imprimir_la_contrasena(tmp_path):
    async def go():
        tester = FakeTester()
        app, keyring, _ = build(tmp_path, tester=tester)
        before = snapshot(cfg_dir(tmp_path))
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot, app.connection("loc"))
            form.query_one("#f-password", Input).value = PW
            await pilot.pause()
            await pilot.click("#test")
            await settle(app, pilot)
            probe = str(form.query_one("#probe", Static).render())
            assert "8.0.36" in probe and "12 ms" in probe and "TLSv1.3, verify_full" in probe
            assert tester.calls[-1]["password"] == PW and tester.calls[-1]["read_only"] is False
            tester.result = TestResult(False, None, None, None, f"acceso denegado ({PW})")
            await click_when_idle(app, pilot, "#test")
            await settle(app, pilot)
            probe = str(form.query_one("#probe", Static).render())
            assert "acceso denegado" in probe and PW not in probe
            tester.error = TimeoutError("sin respuesta")
            await click_when_idle(app, pilot, "#test")
            await settle(app, pilot)
            assert "No se pudo probar" in str(form.query_one("#probe", Static).render())
            assert len(tester.calls) == 3
            assert snapshot(cfg_dir(tmp_path)) == before and keyring.stored == {}
            assert PW not in "\n".join(notices(app))
            assert any("Prueba de Local MySQL falló" in m for m in notices(app, "error"))

    run(go())


def test_probar_en_un_ambiente_de_solo_lectura_lo_avisa_al_probador(tmp_path):
    async def go():
        tester = FakeTester()
        app, _, _ = build(tmp_path, tester=tester)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot, app.connection("prod"))
            await pilot.click("#test")
            await settle(app, pilot)
            assert tester.calls[-1]["read_only"] is True
            assert (
                tester.calls[-1]["password"] is None
            )  # sin tecleo y con llavero: lo lee la sesión
            assert "8.0.36" in str(form.query_one("#probe", Static).render())

    run(go())


# ----------------------------------------------------------- editar y duplicar


def test_editar_conserva_el_id_y_el_secreto_y_con_campo_vacio_no_toca_el_llavero(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot, app.connection("loc"))
            put(form, name="Local renombrada", port="3307")
            await pilot.pause()
            await pilot.click("#save")
            await settle(app, pilot)
            conns = {c.id: c for c in load(connections_path(cfg_dir(tmp_path))).connections}
            assert set(conns) == {"loc", "prod"}
            assert conns["loc"].name == "Local renombrada" and conns["loc"].port == 3307
            assert conns["loc"].secret_ref.ref == "tdb/loc"
            assert keyring.stored == {} and keyring.forgot == []

    run(go())


def test_pedir_siempre_quita_la_referencia_y_olvida_la_contrasena_guardada(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot, app.connection("loc"))
            form.query_one("#c-ask", Checkbox).value = True
            await pilot.pause()
            assert not form.query_one("#c-remember", Checkbox).value
            await pilot.click("#save")
            await settle(app, pilot)
            conns = {c.id: c for c in load(connections_path(cfg_dir(tmp_path))).connections}
            assert conns["loc"].secret_ref is None
            assert keyring.forgot == ["tdb/loc"]

    run(go())


def test_duplicar_no_copia_la_contrasena_y_la_copia_recibe_su_propia_referencia(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.duplicate_connection_prompt(app.connection("loc"))
            prompt = await wait_screen(app, pilot, PromptModal, "#pm-input")
            prompt.query_one("#pm-input", Input).value = "Copia X"
            await pilot.click("#pm-ok")
            await settle(app, pilot)
            conns = {c.id: c for c in load(connections_path(cfg_dir(tmp_path))).connections}
            assert conns["copia-x"].secret_ref.ref == "tdb/copia-x"
            assert conns["copia-x"].host == conns["loc"].host
            assert conns["loc"].secret_ref.ref == "tdb/loc"
            assert keyring.stored == {}

    run(go())


# ---------------------------------------------------------------------- eliminar


def test_eliminar_cierra_sesion_y_consolas_y_olvida_la_contrasena(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await open_conn(app, pilot, "loc")
            session = app.sessions["loc"]
            assert "loc" in app.sessions
            app.delete_connection_prompt(app.connection("loc"))
            modal = await wait_screen(app, pilot, DeleteModal, "#dm-ok")
            text = str(modal.query_one("#dm-body Static").render())
            assert "sesión abierta" in text and "consola" in text and "tdb/loc" in text
            await pilot.click("#dm-ok")
            await settle(app, pilot)
            await pilot.pause()
            ids = [c.id for c in load(connections_path(cfg_dir(tmp_path))).connections]
            assert ids == ["prod"]
            assert app.sessions == {} and keyring.forgot == ["tdb/loc"]
            assert all(ed.conn_id != "loc" for ed in app.query("SqlEditor"))
            assert session.closed and app.current_conn is None and not app.data_panel.tabs

    run(go())


def test_eliminar_en_produccion_exige_el_nombre_exacto(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.delete_connection_prompt(app.connection("prod"))
            modal = await wait_screen(app, pilot, DeleteModal, "#dm-typed")
            ok = modal.query_one("#dm-ok", Button)
            assert ok.disabled
            for wrong in ("prod pg", "Prod PG ", "Prod"):
                modal.query_one("#dm-typed", Input).value = wrong
                await pilot.pause()
                assert ok.disabled
            await pilot.click("#dm-ok")
            await settle(app, pilot)
            assert isinstance(app.screen, DeleteModal)
            modal.query_one("#dm-typed", Input).value = "Prod PG"
            await pilot.pause()
            assert not ok.disabled
            await pilot.click("#dm-ok")
            await settle(app, pilot)
            ids = [c.id for c in load(connections_path(cfg_dir(tmp_path))).connections]
            assert ids == ["loc"] and keyring.forgot == ["tdb/prod"]

    run(go())


def test_eliminar_no_borra_la_contrasena_del_proxy_que_otra_conexion_usa(tmp_path):
    async def go():
        cfg = write_config(tmp_path / "cfg", PROXY)
        app, keyring, _ = build(tmp_path, config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.delete_connection_prompt(app.connection("uno"))
            await wait_screen(app, pilot, DeleteModal, "#dm-ok")
            await pilot.click("#dm-ok")
            await settle(app, pilot)
            assert [c.id for c in load(connections_path(cfg)).connections] == ["dos"]
            assert keyring.forgot == ["tdb/uno"]  # el del proxy lo usa «dos»

    run(go())


# ------------------------------------------------------ cambio externo y sesión abierta


def test_si_el_archivo_cambio_a_mano_ofrece_recargar_sin_pisarlo(tmp_path):
    async def go():
        app, _, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot, app.connection("loc"))
            put(form, name="Mi cambio")
            path = connections_path(cfg_dir(tmp_path))
            extra = (
                '\n[[connections]]\nid = "ext"\nname = "Externa"\nengine = "mysql"\n'
                'host = "h"\nport = 3306\nuser = "u"\nenvironment = "local"\n'
            )
            path.write_text(path.read_text() + extra, encoding="utf-8")
            await pilot.pause()
            await pilot.click("#save")
            ask = await wait_screen(app, pilot, ChoiceModal, "#yes")
            assert "cambió" in str(ask.query_one("#msg", Static).render())
            text = path.read_text()
            assert "Externa" in text and "Mi cambio" not in text
            ask.query_one("#yes", Button).press()
            await settle(app, pilot)
            assert app.connection("ext") is not None
            assert isinstance(app.screen, ConnectionForm)
            await click_when_idle(app, pilot, "#save")
            await settle(app, pilot)
            conns = {c.id: c for c in load(path).connections}
            assert conns["loc"].name == "Mi cambio" and "ext" in conns

    run(go())


def test_editar_host_con_sesion_abierta_pide_reconectar_y_con_transaccion_se_bloquea(tmp_path):
    async def go():
        factory = FakeFactory()
        app, _, _ = build(tmp_path, factory=factory)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await open_conn(app, pilot, "loc")
            form = await open_form(app, pilot, app.connection("loc"))
            put(form, host="127.0.0.2")
            factory.sessions["loc"].in_transaction_ = True
            await pilot.pause()
            before = snapshot(cfg_dir(tmp_path))
            await pilot.click("#save")
            await settle(app, pilot)
            assert snapshot(cfg_dir(tmp_path)) == before
            assert isinstance(app.screen, ConnectionForm)
            assert any("transacción abierta" in m for m in notices(app, "error"))
            factory.sessions["loc"].in_transaction_ = False
            await click_when_idle(app, pilot, "#save")
            await wait_screen(app, pilot, ChoiceModal, "#yes")
            await pilot.click("#yes")
            await settle(app, pilot)
            assert [c["id"] for c in factory.calls].count("loc") == 2
            assert app.connection("loc").host == "127.0.0.2" and "loc" in app.sessions

    run(go())


# --------------------------------------------------------- ambientes y menú


def test_ambiente_nuevo_parte_de_strict_y_una_politica_abierta_pide_confirmar(tmp_path):
    async def go():
        app, _, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.open_environments()
            modal = await wait_screen(app, pilot, EnvironmentsModal, "#ev-new")
            await pilot.click("#ev-new")
            modal.query_one("#ev-name", Input).value = "staging"
            modal.query_one("#ev-color", Input).value = "orange"
            await pilot.pause()
            assert modal.query_one("#ev-template", Select).value == "strict"
            await pilot.click("#ev-save")
            await settle(app, pilot)
            pols = load_policies(policies_path(cfg_dir(tmp_path)))
            assert pols["staging"].rules and any(
                e.name == "staging" and e.policy == "staging" for e in app.config.environments
            )
            await click_when_idle(app, pilot, "#ev-new")
            modal.query_one("#ev-name", Input).value = "libre"
            modal.query_one("#ev-template", Select).value = "open"
            await pilot.pause()
            await click_when_idle(app, pilot, "#ev-save")
            await wait_screen(app, pilot, ChoiceModal, "#no")
            await pilot.click("#no")
            await settle(app, pilot)
            assert "libre" not in load_policies(policies_path(cfg_dir(tmp_path)))

    run(go())


def test_clic_derecho_en_una_conexion_ofrece_editar_y_abre_el_formulario(tmp_path):
    async def go():
        app, _, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            keys = [k for k, _ in app.menu_items("tree", NodeData("conn", "x", "loc"))]
            assert {"conn_edit", "conn_dup", "conn_delete", "conn_new"} <= set(keys)
            folder = [k for k, _ in app.menu_items("tree", NodeData("folder", "Local"))]
            assert {"conn_new", "folder_rename"} <= set(folder)
            await pilot.click("#tree", offset=(6, 1), button=3)
            await pilot.pause()
            await menu_choose_click(app, pilot, "conn_edit")
            form = await wait_screen(app, pilot, ConnectionForm, "#f-name")
            assert form.query_one("#f-name", Input).value == "Local MySQL"
            assert app.folder_path_of(app.ctree.cursor_node.parent) == "Local"

    run(go())


# ----------------------------------------------------------------- diseño


def test_sin_via_de_escritura_del_llavero_la_contrasena_se_guarda_al_conectar_bien(
    tmp_path, monkeypatch
):
    async def go():
        monkeypatch.setattr(conn_ops, "_session_store_password", lambda: None)
        factory = FakeFactory(password=True)
        app, keyring, _ = build(tmp_path, factory=factory, store=False)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot)
            put(form, name="Dev", host="127.0.0.1", user="root")
            form.query_one("#f-environment", Select).value = "local"
            form.query_one("#f-password", Input).value = PW
            await pilot.pause()
            await pilot.click(form.query_one("#save"))
            await settle(app, pilot)
            assert keyring.stored == {} and PW not in all_text(cfg_dir(tmp_path), app)
            assert any("al conectar bien" in m for m in notices(app, "warning"))
            app.connect("dev")
            await settle(app, pilot)
            assert factory.received_password == PW and factory.received_remember is True
            assert not any(isinstance(s, PasswordModal) for s in app.screen_stack)
            assert app._pending_pw == {}

    run(go())


def test_la_referencia_nueva_no_choca_con_la_del_proxy_de_otra_conexion():
    assert secret_ref_for("uno-proxy", {"tdb/uno-proxy"}) == "tdb/uno-proxy-2"
    assert secret_ref_for("uno", {"tdb/uno-proxy"}) == "tdb/uno"
    assert proxy_ref_for("uno", {"tdb/uno-proxy"}) == "tdb/uno-proxy-2"
    assert len(secret_ref_for("x" * 64, {"tdb/" + "x" * 64})) <= 68


def test_cambiar_la_politica_avisa_de_las_sesiones_abiertas_que_la_conservan(tmp_path):
    async def go():
        app, _, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await open_conn(app, pilot, "loc")
            app.save_environment(
                EnvRequest("local", "green", "open", "strict", False), lambda *a: None
            )
            await settle(app, pilot)
            assert any("conservan la política anterior" in m for m in notices(app, "warning"))
            assert load_policies(policies_path(cfg_dir(tmp_path)))["open"].rules

    run(go())


def test_el_formulario_cabe_en_pantallas_chicas_y_enfocar_no_cambia_las_alturas(tmp_path):
    async def go():
        for size in ((60, 20), (200, 60)):
            app, _, _ = build(tmp_path / f"{size[0]}")
            async with app.run_test(size=size) as pilot:
                await pilot.pause()
                form = await open_form(app, pilot)
                for wid in ("#save", "#test", "#cancel"):
                    r = form.query_one(wid).region
                    assert r.height >= 1 and r.right <= size[0] and r.bottom <= size[1]
                host = form.query_one("#f-host", Input)
                before = (host.region.height, form.query_one("#tabs").region.height)
                host.focus()
                await pilot.pause()
                assert (host.region.height, form.query_one("#tabs").region.height) == before

    run(go())


def test_tunel_proxy_con_usuario_guarda_la_contrasena_en_su_propia_referencia(tmp_path):
    async def go():
        app, keyring, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot)
            put(form, name="Con Proxy", host="db.interna", user="app")
            form.query_one("#f-environment", Select).value = "local"
            form.query_one("#tunnel_kind-proxy", RadioButton).value = True
            await pilot.pause()
            put(form, proxy_host="127.0.0.1", proxy_user="px")
            form.query_one("#f-proxy_password", Input).value = "px-secret-1"
            await pilot.pause()
            assert form.query_one("#f-proxy_port", Input).value == "1080"
            await pilot.click(form.query_one("#save"))
            await settle(app, pilot)
            made = app.connection("con-proxy")
            assert made.tunnel.proxy.secret_ref.ref == "tdb/con-proxy-proxy"
            assert keyring.stored == {"tdb/con-proxy-proxy": "px-secret-1"}
            assert "px-secret-1" not in all_text(cfg_dir(tmp_path), app)

    run(go())


def test_tls_disabled_limpia_las_rutas_y_verify_exige_la_ca(tmp_path):
    async def go():
        app, _, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            form = await open_form(app, pilot)
            put(form, name="Segura", host="db.interna", user="app")
            form.query_one("#f-environment", Select).value = "local"
            form.query_one("#tls_mode-verify_full", RadioButton).value = True
            await pilot.pause()
            assert "obligatorio" in form.errors["tls_ca"]
            put(form, tls_ca="/etc/ssl/ca.pem", tls_cert="/c.pem", tls_key="/c.key")
            await pilot.pause()
            assert "tls_ca" not in form.errors
            form.query_one("#tls_mode-disabled", RadioButton).value = True
            await pilot.pause()
            assert [form.form.tls_ca, form.form.tls_cert, form.form.tls_key] == ["", "", ""]
            await pilot.click(form.query_one("#save"))
            await settle(app, pilot)
            assert "tls" not in connections_path(cfg_dir(tmp_path)).read_text()

    run(go())


def test_mover_y_renombrar_carpeta_reescriben_solo_las_conexiones_afectadas(tmp_path):
    async def go():
        app, _, _ = build(tmp_path)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.rename_folder_prompt("Production")
            prompt = await wait_screen(app, pilot, PromptModal, "#pm-input")
            prompt.query_one("#pm-input", Input).value = "Prod"
            await pilot.click(prompt.query_one("#pm-ok"))
            await settle(app, pilot)
            assert app.connection("prod").folder == "Prod/Clientes"
            app.move_connection_prompt(app.connection("loc"))
            prompt = await wait_screen(app, pilot, PromptModal, "#pm-input")
            prompt.query_one("#pm-input", Input).value = "Prod/Clientes"
            await pilot.click(prompt.query_one("#pm-ok"))
            await settle(app, pilot)
            assert app.connection("loc").folder == "Prod/Clientes"
            assert app.connection("loc").name == "Local MySQL"

    run(go())
