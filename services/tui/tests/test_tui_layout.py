# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de los paneles redimensionables: geometría pura, persistencia, arrastre y teclado.
from __future__ import annotations

import random

import pytest
from fake_session import FakeFactory
from tdb_tui import layout as L
from tdb_tui.widgets import ConnectionTree
from tui_helpers import SIZE, drag, make_app, notices, open_conn, run, settle, wait_for

SIZES = [(60, 20), (80, 24), (120, 40), (200, 60), (60, 60), (200, 20)]


# ------------------------------------------------------------------- puro


def test_fit_respeta_minimos_cuando_hay_espacio_y_reparte_cuando_no():
    rng = random.Random(7)  # noqa: S311
    for _ in range(3000):
        lo_a, lo_b = rng.randint(1, 30), rng.randint(1, 30)
        total, want = rng.randint(2, 300), rng.randint(-50, 400)
        first = L.fit(want, total, lo_a, lo_b)
        assert 1 <= first <= max(total, 2) - 1
        if total >= lo_a + lo_b:
            assert lo_a <= first <= total - lo_b


@pytest.mark.parametrize("w,h", SIZES)
def test_los_tamanos_derivados_nunca_ocultan_un_panel(w, h):
    rng = random.Random(w * 1000 + h)  # noqa: S311
    for _ in range(400):
        want = rng.randint(-20, 400)
        side = L.side_width(want, w)
        assert side >= 1 and w - 1 - side >= 1
        if w - 1 >= L.SIDEBAR_MIN + L.CENTER_MIN:
            assert side >= L.SIDEBAR_MIN and w - 1 - side >= L.CENTER_MIN
        work = max(w - L.SIDEBAR_MIN - 1, 10)
        data = L.data_width(want if want % 3 else None, work)
        assert data >= 1 and work - 1 - data >= 1
        if work - 1 >= L.LEFT_MIN + L.DATA_MIN:
            assert data >= L.DATA_MIN and work - 1 - data >= L.LEFT_MIN
        left_h = h - 4
        res = L.results_height(want if want % 3 else None, left_h)
        assert res >= 1 and left_h - 1 - res >= 1
        if left_h - 1 >= L.EDITOR_MIN + L.RESULTS_MIN:
            assert res >= L.RESULTS_MIN and left_h - 1 - res >= L.EDITOR_MIN


def test_layout_ida_y_vuelta_y_valores_opcionales():
    for state in (
        L.LayoutState(),
        L.LayoutState(20, 9, 55),
        L.LayoutState(34, None, 40),
        L.LayoutState(16, 5, None),
    ):
        assert L.parse_layout(L.dump_layout(state)) == state


@pytest.mark.parametrize(
    "text",
    [
        "esto no es toml [",
        "sidebar = 'ancho'",
        "sidebar = true",
        "sidebar = 0",
        "sidebar = 5000",
        "sidebar = 30\nextra = 1",
        "schema_version = 9",
        "sidebar = 30.5",
        "\x00\x01",
    ],
)
def test_layout_corrupto_cae_a_fabrica_con_mensaje(tmp_path, text):
    path = tmp_path / "layout.toml"
    path.write_bytes(text.encode())
    state, error = L.load_layout(path)
    assert state == L.LayoutState() and error and "layout.toml" in error


def test_layout_binario_no_utf8_y_archivo_ausente(tmp_path):
    path = tmp_path / "layout.toml"
    path.write_bytes(b"\xff\xfe\x00\x00")
    state, error = L.load_layout(path)
    assert state == L.LayoutState() and error
    assert L.load_layout(tmp_path / "no-existe.toml") == (L.LayoutState(), None)


def test_guardar_es_atomico_0600_y_no_deja_temporales(tmp_path):
    path = tmp_path / "estado" / "layout.toml"
    assert L.save_layout(path, L.LayoutState(30, 8, 50)) is None
    assert path.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in path.parent.iterdir()] == ["layout.toml"]
    assert L.load_layout(path) == (L.LayoutState(30, 8, 50), None)
    path.parent.chmod(0o500)
    try:
        err = L.save_layout(path, L.LayoutState())
    finally:
        path.parent.chmod(0o700)
    assert err is None or "layout.toml" in err


def test_state_dir_respeta_xdg_y_cae_a_local_state(tmp_path):
    assert L.state_dir({"XDG_STATE_HOME": str(tmp_path)}, tmp_path / "h") == tmp_path / "tdb"
    assert L.state_dir({}, tmp_path / "h") == tmp_path / "h" / ".local/state/tdb"
    assert L.state_dir({"XDG_STATE_HOME": "relativo"}, tmp_path / "h").parts[-3:] == (
        ".local",
        "state",
        "tdb",
    )


# ------------------------------------------------------------------ con la tui


def widths(app):
    q = app.query_one
    return {
        "side": q("#sidebar").outer_size.width,
        "center": q("#center").size.width,
        "editors": q("#editors").size.height,
        "results": q("#results").outer_size.height,
    }


def test_arrastrar_el_divisor_lateral_cambia_el_ancho_y_se_persiste(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert widths(app)["side"] == 34
            await drag(pilot, "#split-side", (50, 10))
            assert app.query_one("#sidebar").outer_size.width == 50
            assert app.pane_layout.state.sidebar == 50
        state, error = L.load_layout(tmp_path / "state" / "layout.toml")
        assert error is None and state.sidebar == 50

    run(go())


def test_arrastre_sin_soltar_mueve_pero_no_guarda_hasta_soltar(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await drag(pilot, "#split-side", (44, 10), release=False)
            assert app.query_one("#sidebar").outer_size.width == 44
            assert not (tmp_path / "state" / "layout.toml").exists()
            await pilot.mouse_up(offset=(44, 10))
            await pilot.pause()
            assert (tmp_path / "state" / "layout.toml").exists()

    run(go())


@pytest.mark.parametrize("size", SIZES)
def test_arrastres_extremos_respetan_minimos_y_nunca_ocultan_un_panel(tmp_path, size):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        w, h = size
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            for target in ((0, 1), (w - 1, 1), (w // 2, 1)):
                await drag(pilot, "#split-side", target)
                side, center = app.query_one("#sidebar"), app.query_one("#center")
                assert side.outer_size.width >= 1 and center.size.width >= 1
                if w - 1 >= L.SIDEBAR_MIN + L.CENTER_MIN:
                    assert side.outer_size.width >= L.SIDEBAR_MIN
                    assert center.size.width >= L.CENTER_MIN
            for target in ((5, 0), (5, h - 1), (5, h // 2)):
                await pilot.mouse_down("#split-results")
                await pilot.hover(offset=target)
                await pilot.mouse_up(offset=target)
                await pilot.pause()
                ed, res = app.query_one("#editors"), app.query_one("#results")
                assert ed.size.height >= 1 and res.outer_size.height >= 1
                left = app.query_one("#left").size.height
                if left - 1 >= L.EDITOR_MIN + L.RESULTS_MIN:
                    assert ed.size.height >= L.EDITOR_MIN and res.outer_size.height >= L.RESULTS_MIN

    run(go())


def test_divisor_resultados_arrastra_y_el_editor_conserva_su_minimo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            before = widths(app)["results"]
            sp = app.query_one("#split-results")
            await drag(pilot, "#split-results", (sp.region.x + 3, sp.region.y - 6))
            assert app.query_one("#results").outer_size.height > before
            assert app.pane_layout.state.results == app.query_one("#results").outer_size.height

    run(go())


def test_teclado_en_el_divisor_flechas_shift_y_home(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.query_one("#split-side").focus()
            await pilot.press("right")
            await pilot.pause()
            assert app.query_one("#sidebar").outer_size.width == 35
            await pilot.press("shift+left")
            await pilot.pause()
            assert app.query_one("#sidebar").outer_size.width == 35 - L.BIG_STEP
            await pilot.press("up")  # eje que no aplica a un divisor vertical
            await pilot.pause()
            assert app.query_one("#sidebar").outer_size.width == 35 - L.BIG_STEP
            await pilot.press("home")
            await pilot.pause()
            assert app.query_one("#sidebar").outer_size.width == L.SIDEBAR_DEFAULT
            app.query_one("#split-results").focus()
            before = app.query_one("#results").outer_size.height
            await pilot.press("up")
            await pilot.pause()
            assert app.query_one("#results").outer_size.height == before + 1

    run(go())


def test_restablecer_diseno_desde_la_paleta_borra_las_preferencias(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await drag(pilot, "#split-side", (55, 10))
            assert app.query_one("#sidebar").outer_size.width == 55
            titles = {c.title: c for c in app.get_system_commands(app.screen)}
            titles["Restablecer diseño"].callback()
            await pilot.pause()
            assert app.query_one("#sidebar").outer_size.width == L.SIDEBAR_DEFAULT
            assert L.load_layout(tmp_path / "state" / "layout.toml")[0] == L.LayoutState()
            assert "Diseño restablecido" in notices(app)

    run(go())


def test_layout_guardado_se_aplica_al_arrancar_y_se_reacota_en_pantalla_chica(tmp_path):
    async def go():
        L.save_layout(tmp_path / "state" / "layout.toml", L.LayoutState(60, 12, 90))
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=(60, 20)) as pilot:

            def sidebar() -> int:
                return app.query_one("#sidebar").outer_size.width

            # el diseño se acota tras el refresco: se espera el resultado, no un solo ciclo
            await wait_for(
                lambda: 0 < sidebar() < 60 and app.query_one("#center").size.width, pilot
            )
            await pilot.resize_terminal(200, 60)
            await wait_for(lambda: sidebar() == 60, pilot)

    run(go())


def test_layout_corrupto_avisa_y_arranca_con_valores_de_fabrica(tmp_path):
    async def go():
        path = tmp_path / "state" / "layout.toml"
        path.parent.mkdir(parents=True)
        path.write_text("sidebar = [[[", encoding="utf-8")
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.query_one("#sidebar").outer_size.width == L.SIDEBAR_DEFAULT
            assert any("Diseño inválido" in m for m in notices(app, "warning"))
            assert path.read_text(encoding="utf-8") == "sidebar = [[["  # no se pisa solo

    run(go())


def test_ocultar_la_barra_lateral_oculta_su_divisor(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("ctrl+b")
            await pilot.pause()
            assert not app.query_one("#split-side").display
            await pilot.press("ctrl+b")
            await pilot.pause()
            assert app.query_one("#split-side").display
            assert app.query_one("#sidebar").outer_size.width == L.SIDEBAR_DEFAULT

    run(go())


def test_alturas_y_posiciones_no_cambian_al_enfocar_los_divisores(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            ids = ["#split-side", "#split-results", "#tree", "#editors", "#results"]
            base = {i: app.query_one(i).region for i in ids}
            for focus in ("#split-side", "#split-results", "#tree"):
                app.query_one(focus).focus()
                await pilot.pause()
                assert {i: app.query_one(i).region for i in ids} == base

    run(go())


def test_el_ancho_del_arbol_no_cambia_al_abrir_conexiones(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await drag(pilot, "#split-side", (40, 5))
            await open_conn(app, pilot, "loc")
            await settle(app, pilot)
            assert app.query_one("#sidebar").outer_size.width == 40
            assert app.query_one(ConnectionTree).size.width <= 40

    run(go())


# ----------------------------------------------------------------- sabotajes


def test_sabotaje_sin_arrastre_el_ancho_no_cambia_y_la_prueba_real_fallaria(tmp_path, monkeypatch):
    monkeypatch.setattr(L.Splitter, "on_mouse_down", lambda self, event: None)

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            await drag(pilot, "#split-side", (50, 10))
            side = app.query_one("#sidebar")
            assert side.outer_size.width != 50  # el test de arrastre exige == 50

    run(go())


def test_sabotaje_sin_acotar_se_violan_los_minimos(monkeypatch):
    monkeypatch.setattr(L, "fit", lambda want, total, lo_a, lo_b: want)
    assert L.side_width(2, 120) < L.SIDEBAR_MIN
    assert L.results_height(1000, 30) >= 30  # el editor desaparecería


def test_sabotaje_si_se_guarda_sin_atomicidad_un_corte_deja_basura(tmp_path, monkeypatch):
    path = tmp_path / "layout.toml"
    L.save_layout(path, L.LayoutState(30, None, None))

    def corta(p, text, mode=0o600):
        p.write_text(text[:6], encoding="utf-8")  # escritura directa y truncada
        raise OSError("disco lleno")

    monkeypatch.setattr(L, "write_atomic", corta)
    assert L.save_layout(path, L.LayoutState(44, 9, 55)) is not None
    state, error = L.load_layout(path)
    assert error is not None  # con escritura directa el archivo queda corrupto; la real no


def test_tamanos_de_fabrica_40_editor_60_resultados_y_el_guardado_manda(tmp_path):
    assert L.results_height(None, 41) == 24 and 40 - 24 == 16  # 40 % editor
    assert (
        L.results_height(None, 20) >= L.RESULTS_MIN
        and 19 - L.results_height(None, 20) >= L.EDITOR_MIN
    )  # respeta mínimos
    assert L.results_height(12, 41) == 12  # preferencia del usuario intacta

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            ed, res = widths(app)["editors"], widths(app)["results"]
            assert abs(ed / (ed + res) - 0.4) < 0.06
            app.pane_layout.drag_to("results", 0, 5)
            app.pane_layout.reset("results")
            await pilot.pause()
            assert app.pane_layout.state.results is None
            assert widths(app)["results"] == res  # «Restablecer diseño» vuelve al 60 %

    run(go())
