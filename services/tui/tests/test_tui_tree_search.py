# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del buscador del árbol: coincidencia pura, resaltado, expansión, flechas, Enter y Esc.
from __future__ import annotations

from fake_session import FakeFactory
from tdb_tui.schema_tree import ConnectionTree, TreeFilter
from tdb_tui.tree_search import effective_mode, positions
from tui_helpers import (
    SIZE,
    click_when_idle,
    make_app,
    open_conn,
    run,
    settle,
    settle_data,
    tree_find,
    wait_for,
)

NAMES = ["llx_user", "llx_group", "categoría", "users"]


def test_coincidencia_sin_mayusculas_ni_acentos_y_difusa():
    assert positions("Categoría", "CATEGORIA", "substring") == list(range(9))
    assert positions("llx_user", "llx", "substring") == [0, 1, 2]
    assert positions("llx_user", "lxus", "substring") is None
    assert positions("llx_user", "lxus", "fuzzy") == [1, 2, 4, 5]  # la subsecuencia más compacta
    assert positions("straße", "strasse", "substring") == [0, 1, 2, 3, 4, 5]  # ß ocupa dos letras
    assert effective_mode(NAMES, "lxus", "auto") == "fuzzy"
    assert effective_mode(NAMES, "llx", "auto") == "substring"


async def on_cursor(tree, pilot, name):
    await wait_for(
        lambda: tree.cursor_node is not None and tree.cursor_node.data.name == name, pilot
    )


async def prepare(app, pilot, names):
    await open_conn(app, pilot)
    s = app.sessions["loc"]
    s.current_db = "app"
    s.tables["app"] = names
    tree = app.query_one(ConnectionTree)
    tree_find(tree, "app").expand()
    await settle(app, pilot)
    return tree, s


def test_lxus_encuentra_llx_user_con_recuadro_expande_y_esc_restaura(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            tree, _ = await prepare(app, pilot, NAMES)
            group = tree_find(tree, "app").children[0]
            tree_find(tree, "llx_user").expand()
            await settle(app, pilot)
            group.collapse()
            tree.focus()
            await pilot.press("ctrl+f", "l", "x", "u", "s")
            await pilot.pause()
            assert group.is_expanded and group.label.plain == "tables (1/4)"
            hit = group.children[0].label
            assert hit.plain.endswith("llx_user")
            off = len(hit.plain) - len("llx_user")
            marked = {
                i
                for s in hit.spans
                if "reverse" in str(s.style)
                for i in range(s.start - off, s.end - off)
            }
            assert marked == {1, 2, 4, 5}  # l, x, u, s de «lxus»
            info = app.query_one("#tree-search-info")
            assert str(info.render()) == "1 de 4"
            await pilot.press("escape")
            await pilot.pause()
            assert not group.is_expanded and group.label.plain == "tables (4)"
            group.expand()
            await settle(app, pilot)
            assert tree_find(tree, "llx_user").is_expanded  # la tabla abierta antes sigue abierta
            assert not app.query_one(TreeFilter).display and app.focused is tree

    run(go())


def test_sin_coincidencias_avisa_y_flechas_recorren_y_enter_abre_la_tabla(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            tree, _ = await prepare(app, pilot, NAMES)
            tree.focus()
            await pilot.press("slash", "q", "q", "q")
            await pilot.pause()
            assert str(app.query_one("#tree-search-info").render()) == "Sin coincidencias"
            await pilot.press("backspace", "backspace", "backspace", "u", "s")
            await pilot.pause()
            assert str(app.query_one("#tree-search-info").render()) == "2 de 4"  # llx_user y users
            await on_cursor(tree, pilot, "llx_user")
            await pilot.press("down")
            await on_cursor(tree, pilot, "users")
            await pilot.press("down")
            await on_cursor(tree, pilot, "llx_user")  # circular
            await pilot.press("enter")
            await settle_data(app, pilot)
            assert [t.table for t in app.data_panel.tabs] == ["llx_user"]

    run(go())


def test_clic_en_modo_cambia_a_subcadena_y_clic_en_cargar_trae_la_base_activa(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot)
            s = app.sessions["loc"]
            s.current_db = "app"
            s.tables["app"] = NAMES
            tree = app.query_one(ConnectionTree)
            tree.focus()
            await pilot.press("slash", "l", "x", "u", "s")
            await pilot.pause()
            assert not app.query_one("#ts-load").disabled  # la base activa aún no se cargó
            await click_when_idle(app, pilot, "#ts-load")
            await wait_for(lambda: tree_find(tree, "llx_user") is not None, pilot)
            await settle(app, pilot)
            assert str(app.query_one("#tree-search-info").render()) == "1 de 4"
            assert app.query_one("#ts-load").disabled
            await click_when_idle(
                app, pilot, "#ts-mode"
            )  # auto -> subcadena: «lxus» ya no coincide
            await pilot.pause()
            assert str(app.query_one("#ts-mode").label) == "subcad."
            assert str(app.query_one("#tree-search-info").render()) == "Sin coincidencias"

    run(go())


def test_escribir_con_el_arbol_enfocado_empieza_la_busqueda_sin_atajo(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            tree, _ = await prepare(app, pilot, NAMES)
            tree.focus()
            await pilot.press("l", "l", "x")
            await pilot.pause()
            box = app.query_one(TreeFilter)
            assert box.display and box.value == "llx"
            assert " de " in str(app.query_one("#tree-search-info").render())
            await pilot.press("escape")
            await pilot.pause()
            assert not box.display and app.focused is tree

    run(go())
