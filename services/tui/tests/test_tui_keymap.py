# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# keymap.toml: sobrescritura, errores a defaults con notify, teclas de Textual, conflictos y ayuda.
from pathlib import Path

import pytest
from fake_session import FakeFactory
from tdb_config import ConfigError
from tdb_tui.keymap import KEYMAP, normalize_key, read_keymap_file, resolve_keymap
from tdb_tui.screens import HelpModal
from tui_helpers import SIZE, make_app, notices, open_conn, run, settle, wait_for


def loader(data=None, exc=None):
    def load(config_dir, valid_actions):
        assert set(valid_actions) == set(KEYMAP)
        if exc is not None:
            raise exc
        return data

    return load


def app_with(tmp_path, data=None, exc=None):
    return make_app(tmp_path, FakeFactory(), keymap_loader=loader(data, exc))


def executed(f) -> int:
    return len(f.sessions["loc"].run_calls)


async def exec_count(app, pilot, f, key):
    ed = await open_conn(app, pilot, text="select 1;")
    ed.focus()
    before = executed(f)
    await pilot.press(key)
    await settle(app, pilot)
    return executed(f) - before


def test_los_defaults_no_tienen_teclas_repetidas():
    seen = [k for keys in KEYMAP.values() for k in keys]
    assert len(seen) == len(set(seen))
    assert resolve_keymap({}) == KEYMAP


@pytest.mark.parametrize(
    ("raw", "norm"),
    [("ctrl+enter", "ctrl+enter"), ("shift+ctrl+f5", "ctrl+shift+f5"), ("F9", "f9"), ("x", "x")],
)
def test_normalize_key_acepta_nombres_de_textual(raw, norm):
    assert normalize_key(raw) == norm


@pytest.mark.parametrize(
    "raw", ["cmd+enter", "ctrl+bogus", "f99", "esc2", "esc", "ctrl+ctrl+a", "ctrl+", "shift+c"]
)
def test_normalize_key_rechaza_nombres_inexistentes(raw):
    with pytest.raises(ValueError):
        normalize_key(raw)


@pytest.mark.parametrize("raw", ["ctrl+shift+c", "shift+f5", "question_mark", "escape", "pagedown"])
def test_normalize_key_acepta_formas_que_textual_emite(raw):
    assert normalize_key(raw) == raw


def test_keymap_valido_sobrescribe_y_reemplaza_la_antigua(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f, keymap_loader=loader({"execute": ("f12", "ctrl+j")}))
        async with app.run_test(size=SIZE) as pilot:
            assert app.keymap["execute"] == ("f12", "ctrl+j")
            assert app.keymap["execute_all"] == ("f6",)
            assert app.keymap_error is None
            assert await exec_count(app, pilot, f, "f12") == 1
            assert await exec_count(app, pilot, f, "f5") == 0
            assert await exec_count(app, pilot, f, "ctrl+e") == 0
            assert await exec_count(app, pilot, f, "ctrl+j") == 1
            assert not notices(app, "error")

    run(go())


def test_la_accion_de_tabla_tambien_se_reasigna(tmp_path):
    async def go():
        app = app_with(tmp_path, {"copy_cell": ("y",)})
        async with app.run_test(size=SIZE) as pilot:
            app.set_focus(app.results.table)
            await pilot.pause()
            acts = {k: v.binding.action for k, v in app.active_bindings.items()}
            assert acts["y"] == "copy_cell" and "c" not in acts and acts["C"] == "copy_row"

    run(go())


def test_recarga_en_caliente_reasigna_tabla_y_refresca_la_barra(tmp_path):
    async def go():
        data = {"copy_cell": ("y",), "execute_all": ("f12",)}
        app = make_app(tmp_path, FakeFactory(), keymap_loader=lambda d, v: dict(data))
        async with app.run_test(size=SIZE) as pilot:
            data.update(copy_cell=("z",), execute_all=("f11",))
            app.action_reload_config()
            app.set_focus(app.results.table)
            await wait_for(
                lambda: (
                    {k.action: k.key_display for k in app.query("FooterKey")}.get("execute_all")
                    == "f11"
                ),
                pilot,
            )
            acts = {k: v.binding.action for k, v in app.active_bindings.items()}
            assert acts["z"] == "copy_cell" and "y" not in acts and "c" not in acts

    run(go())


def test_error_de_config_usa_defaults_y_notifica(tmp_path):
    async def go():
        err = ConfigError("keymap.toml", 3, "keys.execute", "acción desconocida")
        f = FakeFactory()
        app = make_app(tmp_path, f, keymap_loader=loader(exc=err))
        async with app.run_test(size=SIZE) as pilot:
            assert app.keymap == KEYMAP
            msgs = notices(app, "error")
            assert any("keymap.toml:3" in m and "keys.execute" in m for m in msgs)
            assert await exec_count(app, pilot, f, "f5") == 1

    run(go())


def test_error_inesperado_del_cargador_no_es_traceback(tmp_path):
    async def go():
        app = app_with(tmp_path, exc=PermissionError("denegado"))
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.keymap == KEYMAP
            assert any("denegado" in m for m in notices(app, "error"))

    run(go())


def test_tecla_invalida_de_textual_cae_a_defaults(tmp_path):
    async def go():
        f = FakeFactory()
        app = make_app(tmp_path, f, keymap_loader=loader({"execute": ("ctrl+bogus",)}))
        async with app.run_test(size=SIZE) as pilot:
            assert app.keymap == KEYMAP
            msgs = notices(app, "error")
            assert any("keys.execute" in m and "bogus" in m for m in msgs)
            assert await exec_count(app, pilot, f, "f5") == 1

    run(go())


def test_conflicto_con_tecla_por_defecto_de_otra_accion_nombra_ambas(tmp_path):
    async def go():
        app = app_with(tmp_path, {"execute": ("f6",)})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.keymap == KEYMAP
            msg = next(m for m in notices(app, "error") if "f6" in m)
            assert "'execute'" in msg and "'execute_all'" in msg

    run(go())


def test_mover_la_tecla_de_otra_accion_sobrescrita_no_es_conflicto(tmp_path):
    async def go():
        app = app_with(tmp_path, {"execute": ("f6",), "execute_all": ("f12",)})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.keymap["execute"] == ("f6",) and app.keymap["execute_all"] == ("f12",)
            assert not notices(app, "error")

    run(go())


def test_conflicto_entre_dos_acciones_sobrescritas(tmp_path):
    async def go():
        app = app_with(tmp_path, {"execute": ("f12",), "execute_all": ("f12",)})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.keymap == KEYMAP
            assert any("f12" in m for m in notices(app, "error"))

    run(go())


def test_la_ayuda_muestra_las_teclas_efectivas(tmp_path):
    async def go():
        app = app_with(tmp_path, {"execute": ("f12",)})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f1")
            await pilot.pause()
            assert isinstance(app.screen, HelpModal)
            text = str(app.screen.query_one("#keys").render())
            assert "f12" in text and "ctrl+enter" not in text and "f5" not in text
            assert not app.screen.query("#keymap-error")

    run(go())


def test_la_ayuda_muestra_el_error_del_keymap(tmp_path):
    async def go():
        err = ConfigError("keymap.toml", 7, "keys.help", "tecla repetida")
        app = make_app(tmp_path, FakeFactory(), keymap_loader=loader(exc=err))
        async with app.run_test(size=SIZE) as pilot:
            await pilot.press("f1")
            await pilot.pause()
            text = str(app.screen.query_one("#keymap-error").render())
            assert "keymap.toml:7" in text and "keys.help" in text
            assert "ctrl+enter" in str(app.screen.query_one("#keys").render())

    run(go())


def test_la_barra_inferior_muestra_la_tecla_efectiva(tmp_path):
    async def go():
        app = app_with(tmp_path, {"execute_all": ("f12",)})
        async with app.run_test(size=SIZE) as pilot:
            await wait_for(
                lambda: "execute_all" in {k.action for k in app.query("FooterKey")}, pilot
            )
            shown = {k.action: k.key_display for k in app.query("FooterKey")}
            assert shown["execute_all"] == "f12"
            assert shown["next_page"] == "f8"

    run(go())


def test_recargar_configuracion_aplica_el_keymap_en_caliente(tmp_path):
    async def go():
        data = {"execute": ("f5",)}
        f = FakeFactory()
        app = make_app(tmp_path, f, keymap_loader=lambda d, v: data)
        async with app.run_test(size=SIZE) as pilot:
            assert await exec_count(app, pilot, f, "f12") == 0
            data["execute"] = ("f12",)
            app.action_reload_config()
            await pilot.pause()
            assert await exec_count(app, pilot, f, "f12") == 1
            assert await exec_count(app, pilot, f, "f5") == 0
            assert any("Atajos recargados" in m for m in notices(app, "information"))

    run(go())


def test_recargar_con_error_vuelve_a_defaults(tmp_path):
    async def go():
        state = {"data": {"execute": ("f12",)}}
        f = FakeFactory()
        app = make_app(tmp_path, f, keymap_loader=lambda d, v: state["data"])
        async with app.run_test(size=SIZE) as pilot:
            state["data"] = {"execute": ("ctrl+bogus",)}
            app.action_reload_config()
            await pilot.pause()
            assert app.keymap == KEYMAP
            assert await exec_count(app, pilot, f, "f5") == 1
            assert any("bogus" in m for m in notices(app, "error"))

    run(go())


def test_archivo_real_con_el_cargador_de_tdb_config(tmp_path):
    cfg = tmp_path / "c"
    cfg.mkdir()
    (cfg / "keymap.toml").write_text(
        '[keys]\nexecute = ["f11"]\nhelp = ["f12"]\n', encoding="utf-8"
    )
    st = read_keymap_file(cfg)
    assert st.ok and st.keys["execute"] == ("f11",) and st.keys["help"] == ("f12",)
    (cfg / "keymap.toml").write_text('[keys]\nexecute = ["f6"]\n', encoding="utf-8")
    st = read_keymap_file(cfg)
    assert not st.ok and "keymap.toml:2" in st.error and "keys.execute" in st.error
    (cfg / "keymap.toml").write_text('[keys]\nexecute = ["ctrl+bogus"]\n', encoding="utf-8")
    assert "keymap.toml:2" in read_keymap_file(cfg).error
    (cfg / "keymap.toml").write_text("[keys\n", encoding="utf-8")
    st = read_keymap_file(cfg)
    assert not st.ok and st.keys == KEYMAP
    assert read_keymap_file(Path(tmp_path / "no-existe")).keys == KEYMAP
