# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Arranque de la tui: carga de configuración válida, inválida, vacía y referencias rotas.
from fake_session import FakeFactory
from tdb_config import Config, load_dir
from tdb_tui.__main__ import main
from tdb_tui.widgets import ConnectionTree
from tui_helpers import CONNECTIONS, SIZE, make_app, notices, run, settle, write_config


def labels(tree):
    out = []

    def walk(node, depth):
        for child in node.children:
            out.append("  " * depth + child.label.plain)
            walk(child, depth + 1)

    walk(tree.root, 0)
    return out


def test_config_valida_arma_arbol_con_carpetas_anidadas(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            lines = labels(app.query_one(ConnectionTree))
            assert lines[0] == "Local"
            assert lines[1].startswith("  ○ Local MySQL")
            assert "Production" in lines
            assert "  Clientes" in lines
            assert any(x.startswith("    ○ Prod PG") for x in lines)
            assert not app.query_one("#notice").display
            assert app.config_error is None

    run(go())


def test_config_invalida_muestra_archivo_linea_y_campo_sin_traceback(tmp_path):
    async def go():
        bad = CONNECTIONS.replace("port = 3306", "port = 0")
        app = make_app(tmp_path, FakeFactory(), config_path=write_config(tmp_path / "bad", bad))
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            notice = app.query_one("#notice")
            assert notice.display
            text = str(notice.render())
            assert "connections.toml" in text
            assert "Línea:" in text and "Línea: ?" not in text
            assert "connections[0].port" in text
            assert app.config_error is not None
            assert any("Configuración inválida" in m for m in notices(app, "error"))
            assert labels(app.query_one(ConnectionTree)) == []

    run(go())


def test_config_vacia_muestra_estado_vacio_informativo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=tmp_path / "nada")
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            notice = app.query_one("#notice")
            assert notice.display
            assert "Sin conexiones" in str(notice.render())
            assert "connections.toml" in str(notice.render())

    run(go())


def test_recargar_config_corrige_y_notifica(tmp_path):
    async def go():
        cfg = write_config(tmp_path / "c", CONNECTIONS.replace("port = 3306", "port = 0"))
        app = make_app(tmp_path, FakeFactory(), config_path=cfg)
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.config_error is not None
            write_config(cfg)
            app.action_reload_config()
            await pilot.pause()
            assert app.config_error is None
            assert not app.query_one("#notice").display
            assert any("recargada" in m for m in notices(app))

    run(go())


def test_politica_inexistente_no_conecta_y_avisa(tmp_path):
    async def go():
        cfg = write_config(tmp_path / "c")

        def loader(path):
            conf, pols = load_dir(path)
            return conf, {k: v for k, v in pols.items() if k != "strict"}

        factory = FakeFactory()
        app = make_app(tmp_path, factory, config_path=cfg, config_loader=loader)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("prod")
            await settle(app, pilot)
            assert factory.calls == []
            assert any("strict" in m and "no existe" in m for m in notices(app, "error"))

    run(go())


def test_ambiente_inexistente_no_conecta(tmp_path):
    async def go():
        cfg = write_config(tmp_path / "c")

        def loader(path):
            conf, pols = load_dir(path)
            return Config(environments=(), connections=conf.connections), pols

        factory = FakeFactory()
        app = make_app(tmp_path, factory, config_path=cfg, config_loader=loader)
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await settle(app, pilot)
            assert factory.calls == []
            assert any("ambiente" in m for m in notices(app, "error"))

    run(go())


def test_cli_pasa_config_dir(tmp_path, monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, **kw):
            seen.update(kw)

        def run(self):
            seen["ran"] = True

    monkeypatch.setattr("tdb_tui.app.TdbApp", Fake)
    assert main(["--config-dir", str(tmp_path), "--export-dir", str(tmp_path / "x")]) == 0
    assert seen["config_path"] == tmp_path and seen["ran"]
    assert seen["export_dir"] == tmp_path / "x"


def test_sin_open_session_disponible_notifica_error(tmp_path, monkeypatch):
    async def go():
        monkeypatch.setattr("tdb_tui.app.default_factory", lambda: None)
        app = make_app(tmp_path, None)
        app._factory = None
        async with app.run_test(size=SIZE) as pilot:
            app.connect("loc")
            await pilot.pause()
            assert any("no está disponible" in m for m in notices(app, "error"))

    run(go())
