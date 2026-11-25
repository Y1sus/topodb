# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Casilla «Recordar en el llavero»: respuesta del modal, eventos de guardado y no filtración.
import logging

from fake_session import FakeFactory
from tdb_session.api import PasswordAnswer, SecretNotSaved, SecretSaved
from tdb_tui.screens import PasswordModal
from textual.widgets import Checkbox, Input
from tui_helpers import SIZE, make_app, notices, run, settle, wait_for

SECRET = "pw-RECORDAR-77Q"  # noqa: S105


async def ask(app, pilot, value=SECRET, mark=False, key="enter"):
    app.connect("loc")
    await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
    box = app.screen.query_one("#pw", Input)
    box.value = value
    if mark:
        app.screen.query_one("#remember", Checkbox).value = True
    await pilot.pause()
    await pilot.press(key)
    await settle(app, pilot)


def test_el_modal_trae_la_casilla_desmarcada(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(password=True))
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
            box = app.screen.query_one("#remember", Checkbox)
            assert box.value is False
            assert "Recordar en el llavero" in str(box.label)
            await pilot.press("escape")
            await settle(app, pilot)

    run(go())


def test_casilla_desmarcada_devuelve_answer_sin_recordar(tmp_path):
    async def go():
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await ask(app, pilot)
            assert f.answer == PasswordAnswer(SECRET, False)
            assert f.received_remember is False
            assert not any("llavero" in m for m in notices(app))

    run(go())


def test_casilla_marcada_devuelve_answer_con_recordar(tmp_path):
    async def go():
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await ask(app, pilot, mark=True)
            assert f.answer == PasswordAnswer(SECRET, True)
            assert f.received_password == SECRET and f.received_remember is True

    run(go())


def test_casilla_se_marca_con_el_clic(tmp_path):
    async def go():
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await wait_for(lambda: isinstance(app.screen, PasswordModal), pilot)
            app.screen.query_one("#pw", Input).value = SECRET
            await pilot.click("#remember")
            await pilot.click("#ok")
            await settle(app, pilot)
            assert f.answer == PasswordAnswer(SECRET, True)

    run(go())


def test_secret_saved_notifica_informacion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(password=True))
        async with app.run_test(size=SIZE) as pilot:
            await ask(app, pilot, mark=True)
            assert "Contraseña guardada en el llavero" in notices(app, "information")

    run(go())


def test_secret_not_saved_avisa_y_la_sesion_sigue_abierta(tmp_path):
    async def go():
        f = FakeFactory(password=True, save_ok=False, save_reason="sin backend de llavero")
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await ask(app, pilot, mark=True)
            warn = notices(app, "warning")
            assert any("sin backend de llavero" in m for m in warn)
            assert "loc" in app.sessions and not app.connecting
            assert any("Conectado a Local MySQL" in m for m in notices(app))

    run(go())


def test_eventos_sueltos_de_la_sesion_notifican(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            s = f.sessions["loc"]
            s.emit(SecretSaved("tdb/loc"))
            s.emit(SecretNotSaved("disco lleno"))
            await settle(app, pilot)
            assert "Contraseña guardada en el llavero" in notices(app, "information")
            assert any("disco lleno" in m for m in notices(app, "warning"))

    run(go())


def test_la_contrasena_no_aparece_en_logs_ni_notificaciones(tmp_path, caplog):
    async def go():
        caplog.set_level(logging.DEBUG)
        f = FakeFactory(password=True, save_ok=False)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await ask(app, pilot, mark=True)
            blob = " ".join(notices(app)) + " ".join(r.getMessage() for r in caplog.records)
            blob += repr(app.notifications_log) + app.status_text()[0].plain + repr(f.answer)
            blob += "".join(str(n) for n in app.results.message_lines)
            blob += app.export_screenshot()
            assert SECRET not in blob
            assert repr(PasswordAnswer(SECRET, True)).count(SECRET) == 0

    run(go())


def test_cancelar_con_la_casilla_marcada_no_entrega_nada(tmp_path):
    async def go():
        f = FakeFactory(password=True)
        app = make_app(tmp_path, f)
        async with app.run_test(size=SIZE) as pilot:
            await ask(app, pilot, mark=True, key="escape")
            assert f.answer is None and f.prompt_error == "PasswordCancelled"
            assert app.sessions == {}
            assert not any("llavero" in m for m in notices(app))

    run(go())
