# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Avisos sutiles y centro de notificaciones: modos, insignia, filtros, copiar y limpiar.
from __future__ import annotations

import pytest
from fake_session import FakeFactory
from tdb_config import ConfigError
from tdb_tui import notifications as N
from tdb_tui import theme as T
from tdb_tui import toasts
from tdb_tui.notifications_screen import NotificationsScreen
from textual.theme import BUILTIN_THEMES
from textual.widgets._toast import Toast
from tui_helpers import (
    SIZE,
    click_when_idle,
    make_app,
    run,
    wait_for,
    wait_screen,
    write_config,
)

VALID = set(BUILTIN_THEMES)


def test_politica_de_modos_quiet_normal_verbose_y_sin_avisos():
    cases = [  # (modo, severidad, rutinario) -> sale emergente
        ("normal", "information", False, True),
        ("normal", "information", True, False),
        ("quiet", "information", False, False),
        ("quiet", "warning", False, True),
        ("quiet", "error", False, True),
        ("verbose", "information", True, True),
    ]
    for mode, severity, routine, want in cases:
        assert toasts.should_toast(mode, severity, routine) is want
    assert toasts.should_toast("verbose", "error", False, enabled=False) is False


def test_registro_conserva_200_cuenta_no_leidos_y_recorta_el_aviso():
    log: list[N.Notice] = []
    for i in range(250):
        N.record(log, N.Notice(f"m{i}", "error" if i == 249 else "information"))
    assert len(log) == N.CAP and log[0].message == "m50"
    assert N.unread(log) == (200, True)
    assert N.select(log, "error")[0].message == "m249"
    long = N.Notice("x" * 300, "warning", "Título")
    assert len(N.toast_text(long)) == N.TOAST_WIDTH and N.toast_text(long).endswith("…")
    assert "ERROR [Local]" in N.line(N.Notice("boom", "error", conn="Local"))


def test_theme_toml_notifications_valido_y_errores_con_linea():
    _, _, cfg = T.parse_theme_full('[notifications]\nmode = "quiet"\ntoast = false\n', VALID)
    assert cfg == T.NotifyConfig("quiet", False) and T.NotifyConfig() == T.NotifyConfig("normal")
    with pytest.raises(ConfigError, match=r":2"):
        T.parse_theme_full('[notifications]\nmode = "ruidoso"\n', VALID)
    with pytest.raises(ConfigError, match="toast"):
        T.parse_theme_full("[notifications]\ntoast = 3\n", VALID)


def app_with_mode(tmp_path, text):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text(text)
    return make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})


def test_quiet_solo_muestra_atencion_toast_false_ninguno_y_todo_queda_en_el_registro(tmp_path):
    async def go():
        for text, expect in (
            ('[notifications]\nmode = "quiet"\n', 1),
            ("[notifications]\ntoast = false\n", 0),
        ):
            app = app_with_mode(tmp_path, text)
            async with app.run_test(size=SIZE) as pilot:
                await pilot.pause()
                app.notifications_log.clear()
                app._notifications.clear()
                app.notify("info útil")
                app.notify("fallo", severity="error")
                await pilot.pause()
                assert len(app._notifications) == expect
                assert [n.message for n in app.notifications_log] == ["info útil", "fallo"]

    run(go())


def test_aviso_de_una_linea_recortado_sobre_surface_y_el_centro_guarda_el_texto_completo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE, notifications=True) as pilot:
            await pilot.pause()
            app._notifications.clear()
            text = "error muy largo " * 12
            app.notify(text, title="Título", severity="error")
            await wait_for(lambda: list(app.screen.query(Toast)), pilot)
            toast = app.screen.query(Toast).first()
            assert toast.region.height == 1 and toast.region.width <= 60
            assert toast.styles.background.hex.lower() == app.get_css_variables()["surface"].lower()
            assert app.notifications_log[-1].full == f"Título: {text}"

    run(go())


def test_centro_abre_con_f10_filtra_con_clics_copia_y_limpia(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        copied: list[str] = []
        app.copy_to_clipboard = copied.append  # type: ignore[method-assign]
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.notifications_log.clear()
            app.notify("todo bien")
            app.notify("ojo", severity="warning")
            app.notify("se rompió", severity="error")
            await pilot.pause()
            text, _ = app.status_text()
            assert text.plain.startswith(f"{app.icon('inbox')} 3 | ")
            assert any(app.rich_color("tdb-bad") in str(s.style) for s in text.spans)  # en rojo
            await pilot.press("f10")
            screen = await wait_screen(app, pilot, NotificationsScreen)
            assert not app.status_text()[0].plain.startswith(app.icon("inbox"))  # todo leído
            assert [n.message for n in screen.shown] == ["se rompió", "ojo", "todo bien"]
            await click_when_idle(app, pilot, "#nc-err")
            assert [n.message for n in screen.shown] == ["se rompió"]
            await click_when_idle(app, pilot, "#nc-copy")
            assert len(copied) == 1 and "ERROR" in copied[0] and "se rompió" in copied[0]
            await click_when_idle(app, pilot, "#nc-clear")
            assert not app.notifications_log and not screen.shown
            assert screen.query_one("#nc-empty").display
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, NotificationsScreen)

    run(go())
