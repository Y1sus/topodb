# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Conexión: apertura de sesión, fallas, prompt de contraseña, árbol perezoso y ambientes.
import logging

from fake_session import FakeFactory
from tdb_session.api import ConnectFailed
from tdb_tui.screens import PasswordModal
from tdb_tui.widgets import ConnectionTree
from textual.widgets import Input
from tui_helpers import SIZE, make_app, notices, run, settle, wait_for

SECRET = "s3cr3t-PW-ZZ9"  # noqa: S105


def find(tree, name):
    stack = list(tree.root.children)
    while stack:
        n = stack.pop()
        if n.data and n.data.name == name:
            return n
        stack.extend(n.children)
    return None


def test_enter_sobre_conexion_abre_sesion_y_carga_bases(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(ConnectionTree)
            node = find(tree, "Local MySQL")
            tree.move_cursor(node)
            await pilot.press("enter")
            await settle(app, pilot)
            assert f.calls[0]["id"] == "loc" and f.calls[0]["policy"] == "open"
            assert "loc" in app.sessions
            assert any("Conectado a Local MySQL" in m for m in notices(app))
            names = [c.label.plain.removeprefix("● ") for c in node.children]
            assert names == ["app", "other"]
            # conexión y base en uso se marcan igual en todos los ambientes: ◉ y ●
            assert node.label.plain.startswith("◉ Local MySQL")
            assert sum(c.label.plain.startswith("● ") for c in node.children) <= 1
            assert "Local MySQL" in app.status_text()[0].plain

    run(go())


def test_un_clic_no_conecta_doble_clic_si(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(ConnectionTree)
            node = find(tree, "Local MySQL")
            await pilot.click(ConnectionTree, offset=(6, node.line))
            await settle(app, pilot)
            assert f.calls == []
            await pilot.click(ConnectionTree, offset=(6, node.line), times=2)
            await settle(app, pilot)
            assert [c["id"] for c in f.calls] == ["loc"]

    run(go())


def test_falla_de_conexion_notifica_error_y_no_deja_sesion(tmp_path):
    async def go():
        f = FakeFactory(fail=ConnectFailed("túnel caído"))
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            assert app.sessions == {}
            assert any(
                "No se pudo conectar" in m and "túnel caído" in m for m in notices(app, "error")
            )
            assert app.connecting == set()
            assert find(app.query_one(ConnectionTree), "Local MySQL").label.plain.startswith("○")

    run(go())


def test_conexion_duplicada_no_abre_dos_sesiones(tmp_path):
    async def go():
        f = FakeFactory(delay=0.2)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            app.connect("loc")
            await settle(app, pilot)
            assert len(f.calls) == 1
            assert any("Ya se está conectando" in m for m in notices(app, "warning"))
            app.connect("loc")
            assert any("ya está conectada" in m for m in notices(app))

    run(go())


def test_prompt_de_contrasena_llega_a_la_fabrica_y_nunca_se_filtra(tmp_path, caplog):
    async def go():
        caplog.set_level(logging.DEBUG)
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
            box = app.screen.query_one("#pw", Input)
            assert box.password
            box.value = SECRET
            await pilot.pause()
            assert SECRET not in app.export_screenshot()
            await pilot.press("enter")
            await settle(app, pilot)
            assert f.received_password == SECRET
            assert "loc" in app.sessions
            assert box.value == ""
            blob = " ".join(notices(app)) + " ".join(r.getMessage() for r in caplog.records)
            blob += repr(app.notifications_log) + app.status_text()[0].plain
            blob += "".join(str(n) for n in app.results.message_lines)
            assert SECRET not in blob

    run(go())


def test_prompt_cancelado_notifica_cancelacion_sin_error(tmp_path):
    async def go():
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
            await pilot.press("escape")
            await settle(app, pilot)
            assert app.sessions == {}
            assert f.prompt_error == "PasswordCancelled"
            assert any("cancelada" in m for m in notices(app, "warning"))
            assert not notices(app, "error")

    run(go())


def test_carga_perezosa_de_tablas_y_columnas_al_expandir(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            s = app.sessions["loc"]
            tree = app.query_one(ConnectionTree)
            assert "list_tables" not in s.calls
            db = find(tree, "app")
            db.expand()
            await settle(app, pilot)
            assert s.calls.count("list_tables") == 1
            assert [c.label.plain for c in db.children] == ["tables (2)"]
            assert [c.label.plain.split()[-1] for c in db.children[0].children] == [
                "users",
                "orders",
            ]
            db.collapse()
            db.expand()
            await settle(app, pilot)
            assert s.calls.count("list_tables") == 1  # no recarga
            users = find(tree, "users")
            assert "table_info" not in s.calls
            users.expand()
            await settle(app, pilot)
            assert s.calls.count("table_info") == 1
            groups = [c.label.plain for c in users.children]
            assert groups[0] == "columns (2)" and any(g.startswith("indexes") for g in groups)
            assert [c.label.plain.split()[1] for c in users.children[0].children] == ["id", "email"]
            assert any("2 tablas en app" in m for m in notices(app))

    run(go())


def test_error_al_cargar_metadatos_notifica_y_permite_reintento(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            s = app.sessions["loc"]
            s.fail_calls["list_tables"] = RuntimeError("sin permiso")
            tree = app.query_one(ConnectionTree)
            db = find(tree, "app")
            db.expand()
            await settle(app, pilot)
            assert any("sin permiso" in m for m in notices(app, "error"))
            assert not db.data.loaded and not db.data.loading
            del s.fail_calls["list_tables"]
            db.expand()
            await settle(app, pilot)
            assert db.data.loaded

    run(go())


def test_ambiente_se_distingue_por_color(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE):
            tree = app.query_one(ConnectionTree)
            prod = find(tree, "Prod PG").label
            loc = find(tree, "Local MySQL").label
            tones = {c: app.env_tone(*app._env_of(app.connection(c))) for c in ("prod", "loc")}
            assert str(prod.spans[0].style).lower() == tones["prod"].lower()
            assert str(loc.spans[0].style).lower() == tones["loc"].lower()
            assert tones["prod"] != tones["loc"]

    run(go())
