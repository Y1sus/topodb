# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Menús: colocación dentro de la pantalla, aceleradores, alcance por clic y teclado, submenús.
import pytest
from fake_session import FakeFactory
from tdb_contracts import Column, Engine
from tdb_tui.keymap import KEYMAP
from tdb_tui.menu import (
    SEP,
    ContextMenu,
    MenuItem,
    accelerators,
    editor_items,
    flatten,
    leaves,
    menu_size,
    place_menu,
    place_submenu,
    results_items,
    tree_items,
)
from tdb_tui.widgets import ConnectionTree, SqlEditor
from textual import events
from textual.widgets.text_area import Selection
from tui_helpers import (
    SIZE,
    gate_sample,
    make_app,
    menu_choose_click,
    menu_choose_keys,
    menu_find,
    open_conn,
    run,
)

SIZES = [(w, h) for w in (60, 80, 120, 200) for h in (20, 24, 40, 60)]
TREE_KINDS = ("conn", "folder", "db", "table", "column")


def all_menus():
    menus = {"editor": editor_items(KEYMAP), "results": results_items(KEYMAP)}
    for kind in TREE_KINDS:
        for connected in (False, True):
            menus[f"tree-{kind}-{connected}"] = tree_items(kind, connected=connected)
    menus["tree-table-mongo"] = tree_items("table", connected=True, engine=Engine.MONGODB)
    return menus


def inside(x, y, w, h, sw, sh):
    return 0 <= x and 0 <= y and x + w <= sw and y + h <= sh


def test_colocacion_nunca_sale_de_la_pantalla_en_60x20_a_200x60():
    menus = all_menus()
    menus["dropdown"] = [MenuItem(f"db{i}", f"base_{i}") for i in range(500)]
    for sw, sh in SIZES:
        for name, items in menus.items():
            w, h = menu_size(items, sw, sh)
            assert w <= sw and h <= sh, (name, sw, sh)
            for px in range(0, sw, max(sw // 9, 1)):
                for py in range(0, sh, max(sh // 7, 1)):
                    x, y = place_menu(px, py, w, h, sw, sh)
                    assert inside(x, y, w, h, sw, sh), (name, sw, sh, px, py)
                    for row in range(len(items)):
                        for child in (c for c in items[row].children):
                            cw, ch = menu_size(items[row].children, sw, sh)
                            sx, sy = place_submenu(x, w, y + 1 + row, cw, ch, sw, sh)
                            assert inside(sx, sy, cw, ch, sw, sh), (name, sw, sh, child.key)


def test_menus_caben_en_20_filas():
    for name, items in all_menus().items():
        assert len(items) + 2 <= 18, name


def test_aceleradores_unicos_por_menu_y_cada_ítem_activo_tiene_uno():
    for name, items in all_menus().items():
        for level in [items, *[i.children for i in items if i.children]]:
            marks = accelerators(level)
            letters = [level[n].label[at].lower() for n, at in enumerate(marks) if at is not None]
            assert len(letters) == len(set(letters)), name
            for n, item in enumerate(level):
                if item.selectable:
                    assert marks[n] is not None, (name, item.key)


def test_claves_unicas_en_cada_menu():
    for name, items in all_menus().items():
        keys = [i.key for i in flatten(items)]
        assert len(keys) == len(set(keys)), name


def test_separadores_no_son_seleccionables_ni_aceleradores():
    items = [MenuItem("a", "Alfa"), SEP, MenuItem("b", "Beta", enabled=False)]
    assert accelerators(items) == [0, None, None]
    assert not SEP.selectable and not items[2].selectable


CHUNK = 3
REACH = [
    (name, n)
    for name in gate_sample(("editor", "tree-table-True", "results", "tree-conn-True"), 2)
    for n in range(-(-len([i for i in leaves(all_menus()[name]) if i.selectable]) // CHUNK))
]


def _reach_every_leaf(tmp_path, name, part, chooser):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        items = all_menus()[name]
        mine = [i for i in leaves(items) if i.selectable][part * CHUNK : (part + 1) * CHUNK]
        async with app.run_test(size=SIZE) as pilot:
            for leaf in mine:
                out = []
                app.push_screen(ContextMenu(items, 10, 5), out.append)
                await pilot.pause()
                await chooser(app, pilot, leaf.key)
                assert out == [leaf.key], (name, leaf.key, out)

    run(go())


@pytest.mark.parametrize(("name", "part"), REACH)
def test_todo_ítem_activo_es_alcanzable_con_teclado(tmp_path, name, part):
    _reach_every_leaf(tmp_path, name, part, menu_choose_keys)


@pytest.mark.parametrize(("name", "part"), REACH)
def test_todo_ítem_activo_es_alcanzable_con_clic(tmp_path, name, part):
    _reach_every_leaf(tmp_path, name, part, menu_choose_click)


def test_teclado_flechas_envuelven_y_saltan_separadores_y_deshabilitados(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        items = [
            MenuItem("a", "Alfa"),
            SEP,
            MenuItem("b", "Beta", enabled=False),
            MenuItem("c", "Gamma"),
        ]
        async with app.run_test(size=SIZE) as pilot:
            out = []
            app.push_screen(ContextMenu(items, 10, 5), out.append)
            await pilot.pause()
            root = app.screen.root
            assert root.highlighted == 0
            await pilot.press("down")
            assert root.highlighted == 3
            await pilot.press("down")
            assert root.highlighted == 0
            await pilot.press("up")
            assert root.highlighted == 3
            await pilot.press("home")
            assert root.highlighted == 0
            await pilot.press("end")
            assert root.highlighted == 3
            await pilot.press("enter")
            await pilot.pause()
            assert out == ["c"]

    run(go())


def test_clic_en_deshabilitado_y_separador_no_elige(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        items = [
            MenuItem("a", "Alfa"),
            SEP,
            MenuItem("b", "Beta", enabled=False),
        ]
        async with app.run_test(size=SIZE) as pilot:
            out = []
            app.push_screen(ContextMenu(items, 10, 5), out.append)
            await pilot.pause()
            panel = app.screen.root
            for row in (1, 2):
                await pilot.click(offset=(panel.region.x + 3, panel.row_of(row)))
                await pilot.pause()
            assert out == [] and isinstance(app.screen, ContextMenu)
            await pilot.press("b")
            assert out == [] and isinstance(app.screen, ContextMenu)

    run(go())


def test_aceleradora_elige_y_abre_submenu(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            out = []
            items = editor_items(KEYMAP)
            app.push_screen(ContextMenu(items, 10, 5), out.append)
            await pilot.pause()
            menu = app.screen
            await pilot.press("h")
            await pilot.pause()
            assert out == ["history"]
            app.push_screen(ContextMenu(items, 10, 5), out.append)
            await pilot.pause()
            menu = app.screen
            at = [i.key for i in menu.items].index("export")
            letter = menu.items[at].label[menu.root.accels[at]]
            await pilot.press(letter)
            await pilot.pause()
            assert menu.sub is not None and menu.in_sub and out == ["history"]
            await pilot.press("left")
            assert not menu.in_sub and menu.sub is not None
            await pilot.press("escape")
            assert menu.sub is None and isinstance(app.screen, ContextMenu)
            await pilot.press("escape")
            await pilot.pause()
            assert out == ["history", None]

    run(go())


def test_submenu_se_abre_al_pasar_el_raton_y_se_cierra_al_salir_de_la_fila(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            items = editor_items(KEYMAP)
            app.push_screen(ContextMenu(items, 10, 5), lambda _: None)
            await pilot.pause()
            menu = app.screen
            parent, idx = menu_find(menu, "export_csv")
            await pilot.hover(offset=(menu.root.region.x + 3, menu.root.row_of(parent)))
            await pilot.pause()
            assert menu.sub is not None
            sub = menu.sub.region
            assert inside(sub.x, sub.y, sub.width, sub.height, *app.size)
            await pilot.hover(offset=(menu.root.region.x + 3, menu.root.row_of(0)))
            await pilot.pause()
            assert menu.sub is None

    run(go())


def test_clic_fuera_y_escape_cierran_con_none(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            out = []
            app.push_screen(ContextMenu(editor_items(KEYMAP), 10, 5), out.append)
            await pilot.pause()
            await pilot.click(offset=(100, 30))
            await pilot.pause()
            assert out == [None] and not isinstance(app.screen, ContextMenu)
            app.push_screen(ContextMenu(editor_items(KEYMAP), 10, 5), out.append)
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            assert out == [None, None]

    run(go())


def test_clic_exige_bajar_y_soltar_en_la_misma_fila(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            out = []
            items = [MenuItem("a", "Alfa"), MenuItem("b", "Beta")]
            app.push_screen(ContextMenu(items, 10, 5), out.append)
            await pilot.pause()
            panel = app.screen.root
            x = panel.region.x + 3
            await pilot.mouse_down(offset=(x, panel.row_of(0)))
            await pilot.mouse_up(offset=(x, panel.row_of(1)))
            await pilot.pause()
            assert out == []
            await pilot.mouse_up(offset=(x, panel.row_of(1)))
            await pilot.pause()
            assert out == []
            await pilot.mouse_down(offset=(x, panel.row_of(1)))
            await pilot.mouse_up(offset=(x, panel.row_of(1)))
            await pilot.pause()
            assert out == ["b"]

    run(go())


@pytest.mark.parametrize("size", [(60, 20), (200, 60)])
def test_menu_contextual_real_no_se_sale_en_los_extremos(tmp_path, size):
    async def go():
        for _ in (0,):
            app = make_app(tmp_path, FakeFactory())
            async with app.run_test(size=size) as pilot:
                await open_conn(app, pilot, "loc", "select 1;")
                app.results.set_result((Column("a", "x"),), [(1,), (2,)], True, None)
                await pilot.pause()
                ed = app.query_one(SqlEditor)
                spots = [
                    (SqlEditor, (ed.size.width - 2, ed.size.height - 2)),
                    (SqlEditor, (1, 1)),
                    ("#res-table", (3, 2)),
                    (ConnectionTree, (3, 1)),
                ]
                for target, offset in spots:
                    await pilot.click(target, offset=offset, button=3)
                    await pilot.pause()
                    if not isinstance(app.screen, ContextMenu):
                        continue
                    for panel in (app.screen.root, app.screen.sub):
                        if panel is None:
                            continue
                        r = panel.region
                        assert inside(r.x, r.y, r.width, r.height, *size), (size, target, r)
                    menu = app.screen
                    for n, item in enumerate(menu.items):
                        if item.children:
                            menu.root.highlight(n)
                            menu._open_sub(n)
                            await pilot.pause()
                            r = menu.sub.region
                            assert inside(r.x, r.y, r.width, r.height, *size), (size, target, r)
                    await pilot.press("escape")
                    await pilot.press("escape")
                    await pilot.pause()

    run(go())


def test_lista_larga_se_desplaza_y_salta_por_letra(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        items = [MenuItem(f"k{i}", f"{'x' if i % 2 else 'y'}base_{i:03d}") for i in range(300)]
        async with app.run_test(size=(60, 20)) as pilot:
            out = []
            app.push_screen(ContextMenu(items, 5, 2, dropdown=True), out.append)
            await pilot.pause()
            panel = app.screen.root
            r = panel.region
            assert inside(r.x, r.y, r.width, r.height, 60, 20)
            await pilot.press("end")
            assert panel.highlighted == 299 and panel.top + panel.view_h > 299
            await pilot.press("y")
            assert panel.items[panel.highlighted].label.startswith("y")
            await pilot.press("enter")
            await pilot.pause()
            assert out and out[0].startswith("k")

    run(go())


async def raw(app, pilot, cls, x, y, button):
    """Entrega el evento por `App.on_event`, como el driver de la terminal (sin `Click` manual)."""
    app.post_message(cls(None, x, y, 0, 0, button, False, False, False, screen_x=x, screen_y=y))
    await pilot.pause()


@pytest.mark.parametrize(("size", "hide_sidebar"), [((120, 40), False), ((60, 20), True)])
def test_camino_del_driver_abre_con_derecho_y_elige_con_izquierdo(tmp_path, size, hide_sidebar):
    """Abre con el derecho (aunque quede bajo el puntero) y elige con el izquierdo."""

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=size) as pilot:
            ed = app.active_editor()
            ed.text = "abc def"
            ed.selection = Selection((0, 0), (0, 3))
            if hide_sidebar:
                await pilot.press("ctrl+b")
                await pilot.pause()
            px, py = (30, 6) if hide_sidebar else (50, 4)
            await raw(app, pilot, events.MouseDown, px, py, 3)
            await raw(app, pilot, events.MouseUp, px, py, 3)
            menu = app.screen
            assert isinstance(menu, ContextMenu)
            r = menu.root.region
            assert inside(r.x, r.y, r.width, r.height, *size)
            if hide_sidebar:
                assert r.x <= px < r.right and r.y <= py < r.bottom
            assert app.clipboard == "" and isinstance(app.screen, ContextMenu)
            x, y = r.x + 3, menu.root.row_of(1)
            await raw(app, pilot, events.MouseDown, x, y, 1)
            await raw(app, pilot, events.MouseUp, x, y, 1)
            assert not isinstance(app.screen, ContextMenu)
            assert app.clipboard == "abc"

    run(go())
