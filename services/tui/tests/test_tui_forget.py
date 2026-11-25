# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# «Olvidar contraseña guardada» y aviso cuando el llavero entrega una contraseña rechazada.
import tdb_session
from fake_session import FakeFactory
from tdb_session.api import StoredPasswordRejected
from textual.widgets import Tree
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for, wait_screen


class Forget:
    def __init__(self, result=True, exc=None):
        self.result, self.exc, self.calls = result, exc, []

    def __call__(self, connection):
        self.calls.append(connection.id)
        if self.exc:
            raise self.exc
        return self.result


async def confirm(app, pilot, answer="#yes"):
    from tdb_tui.screens import ChoiceModal

    await wait_screen(app, pilot, ChoiceModal, answer)
    await pilot.click(answer)
    await settle(app, pilot)


def test_olvidar_con_algo_guardado_pide_confirmacion_y_notifica(tmp_path):
    async def go():
        fn = Forget(True)
        app = make_app(tmp_path, FakeFactory(), forget_password=fn)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            app.action_forget_password()
            await wait_screen(app, pilot, type(app.screen), "#yes")
            assert fn.calls == []
            await pilot.click("#yes")
            await settle(app, pilot)
            assert fn.calls == ["loc"]
            assert any("Local MySQL olvidada" in m for m in notices(app, "information"))

    run(go())


def test_olvidar_sin_nada_guardado_avisa(tmp_path):
    async def go():
        fn = Forget(False)
        app = make_app(tmp_path, FakeFactory(), forget_password=fn)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            await pilot.press("ctrl+shift+f")
            await confirm(app, pilot)
            assert any("no tenía contraseña guardada" in m for m in notices(app, "warning"))

    run(go())


def test_cancelar_no_llama_al_llavero(tmp_path):
    async def go():
        fn = Forget(True)
        app = make_app(tmp_path, FakeFactory(), forget_password=fn)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            app.action_forget_password()
            await confirm(app, pilot, "#no")
            assert fn.calls == []
            assert any("intacta" in m for m in notices(app, "warning"))

    run(go())


def test_error_del_llavero_notifica(tmp_path):
    async def go():
        fn = Forget(exc=RuntimeError("llavero bloqueado"))
        app = make_app(tmp_path, FakeFactory(), forget_password=fn)
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            app.action_forget_password()
            await confirm(app, pilot)
            assert any("llavero bloqueado" in m for m in notices(app, "error"))

    run(go())


def test_sin_conexion_elegida_avisa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(), forget_password=Forget())
        async with app.run_test(size=SIZE) as pilot:
            app.action_forget_password()
            await pilot.pause()
            assert any("Elige una conexión" in m for m in notices(app, "warning"))

    run(go())


def test_usa_la_conexion_del_cursor_del_arbol_sin_sesion(tmp_path):
    async def go():
        fn = Forget(True)
        app = make_app(tmp_path, FakeFactory(), forget_password=fn)
        async with app.run_test(size=SIZE) as pilot:
            tree = app.query_one(Tree)
            tree.focus()
            await pilot.pause()
            node = app.ctree.conn_node("prod")
            tree.move_cursor(node)
            await pilot.pause()
            app.action_forget_password()
            await confirm(app, pilot)
            assert fn.calls == ["prod"]

    run(go())


def test_por_defecto_usa_tdb_session_forget_password(tmp_path, monkeypatch):
    async def go():
        fn = Forget(True)
        monkeypatch.setattr(tdb_session, "forget_password", fn, raising=False)
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            app.action_forget_password()
            await confirm(app, pilot)
            assert fn.calls == ["loc"]

    run(go())


def test_si_la_funcion_no_existe_avisa(tmp_path, monkeypatch):
    async def go():
        monkeypatch.delattr(tdb_session, "forget_password", raising=False)
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            app.action_forget_password()
            await confirm(app, pilot)
            assert any("forget_password no está disponible" in m for m in notices(app, "error"))

    run(go())


def test_contrasena_guardada_rechazada_avisa_sin_abrir_modal(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "loc")
            s = app.sessions["loc"]
            s.emit(StoredPasswordRejected("tdb/loc"))
            await wait_for(
                lambda: any("guardada fue rechazada" in m for m in notices(app, "warning")), pilot
            )
            assert len(app.screen_stack) == 1
            assert "tdb/loc" not in " ".join(notices(app))

    run(go())
