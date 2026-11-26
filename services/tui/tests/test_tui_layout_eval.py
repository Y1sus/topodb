# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval aleatorio de Fase 7.3: arrastres, tablas, páginas y redimensionados con invariantes fijos.
"""Cada escenario es una caminata al azar (semilla fija) sobre la tui real con una sesión estricta.

Invariantes tras cada paso: ningún panel desaparece ni se sale de la pantalla (y respeta sus
mínimos cuando caben), no hay pestañas repetidas, nunca hay dos cargas de metadatos a la vez y
la página mostrada corresponde a `page * size`.
"""

from __future__ import annotations

import random

import pytest
from fake_session import FakeFactory
from tdb_tui import layout as L
from tdb_tui.schema_tree import ConnectionTree
from textual.pilot import OutOfBounds
from tui_helpers import SIZE, gate_sample, make_app, open_conn, run, settle, settle_data, tree_find

SHARDS = 28
STEPS = 5
SIZES = [(60, 20), (80, 24), (120, 40), (160, 50), (200, 60), (90, 30)]


async def check(app, size, trace):
    w, h = size
    where = f"{size} {trace[-4:]}"
    sidebar, center = app.query_one("#sidebar"), app.query_one("#center")
    if sidebar.display:
        assert sidebar.outer_size.width >= 1 and center.size.width >= 1, where
        if w - 1 >= L.SIDEBAR_MIN + L.CENTER_MIN:
            assert sidebar.outer_size.width >= L.SIDEBAR_MIN, where
            assert center.size.width >= L.CENTER_MIN, where
    ed, res = app.query_one("#editors"), app.query_one("#results")
    assert ed.size.height >= 1 and res.outer_size.height >= 1, where
    left = app.query_one("#left")
    if left.size.height - 1 >= L.EDITOR_MIN + L.RESULTS_MIN:
        assert ed.size.height >= L.EDITOR_MIN and res.outer_size.height >= L.RESULTS_MIN, where
    panel = app.data_panel
    if panel.display:
        assert panel.outer_size.width >= 1 and left.size.width >= 1, where
        work = app.query_one("#work").size.width
        if work - 1 >= L.LEFT_MIN + L.DATA_MIN:
            assert panel.outer_size.width >= L.DATA_MIN and left.size.width >= L.LEFT_MIN, where
        assert panel.region.right <= w and panel.region.bottom <= h, where
    keys = [t.key for t in panel.tabs]
    assert len(keys) == len(set(keys)), where
    s = app.sessions.get("loc")
    if s is not None:
        assert s.max_concurrent <= 1, where
    tab = panel.current
    if tab is not None and tab.loaded and not tab.loading and s is not None and s.select_calls:
        assert tab.page >= 0 and len(tab.rows) <= tab.page_size, where
        assert tab.offset == tab.page * tab.page_size, where


async def step(app, pilot, rng, size, trace):
    w, h = size
    op = rng.choice(
        ["side", "results", "data", "nudge", "open", "close", "toggle", "page", "resize", "filter"]
    )
    trace.append(op)
    if op == "side" and app.query_one("#split-side").display:
        await pilot.mouse_down("#split-side")
        await pilot.hover(offset=(rng.randint(0, w - 1), 3))
        await pilot.mouse_up(offset=(rng.randint(0, w - 1), 3))
    elif op == "results":
        await pilot.mouse_down("#split-results")
        y = rng.randint(1, h - 2)
        await pilot.hover(offset=(10, y))
        await pilot.mouse_up(offset=(10, y))
    elif op == "data" and app.data_panel.display:
        await pilot.mouse_down("#split-data")
        x = rng.randint(0, w - 1)
        await pilot.hover(offset=(x, 5))
        await pilot.mouse_up(offset=(x, 5))
    elif op == "nudge":
        name = rng.choice(["#split-side", "#split-results"])
        app.query_one(name).focus()
        await pilot.press(
            rng.choice(["left", "right", "up", "down", "shift+left", "shift+down", "home"])
        )
    elif op == "open":
        tree = app.query_one(ConnectionTree)
        node = tree_find(tree, rng.choice(["users", "orders"]))
        if node is not None:
            tree.focus()
            tree.move_cursor(node)
            await pilot.press("enter")
    elif op == "close" and app.data_panel.tabs:
        app.data_panel.grid.focus()
        await pilot.press("ctrl+w")
    elif op == "toggle":
        app.action_toggle_data_panel()
    elif op == "page" and app.data_panel.current is not None:
        await pilot.click(rng.choice(["#d-next", "#d-prev", "#d-reload"]))
    elif op == "resize":
        size = rng.choice(SIZES)
        await pilot.resize_terminal(*size)
    elif op == "filter":
        tree = app.query_one(ConnectionTree)
        tree.focus()
        await pilot.press("slash", *rng.choice(["us", "or", "x", ""]))
        await pilot.press("escape")
    await settle_data(app, pilot, timeout=3)
    return size


@pytest.mark.parametrize("shard", gate_sample(range(SHARDS), 4))
def test_eval_caminata_aleatoria_de_diseno_arbol_y_datos(tmp_path, shard):
    rng = random.Random(7300 + shard)  # noqa: S311

    async def go():
        app = make_app(tmp_path, FakeFactory(session_opts={"rows": 450, "strict_busy": True}))
        size = SIZES[shard % len(SIZES)]
        async with app.run_test(size=size) as pilot:
            await open_conn(app, pilot, "loc")
            tree = app.query_one(ConnectionTree)
            tree_find(tree, "app").expand()
            await settle(app, pilot)
            tree.focus()
            tree.move_cursor(tree_find(tree, "users"))
            await pilot.press("enter")
            await settle_data(app, pilot)
            trace: list[str] = []
            for _ in range(STEPS):
                try:
                    size = await step(app, pilot, rng, size, trace)
                except OutOfBounds:
                    continue
                await pilot.pause()
                await check(app, size, trace)

    run(go())


def test_el_eval_usa_un_tamano_valido():
    assert SIZE[0] >= 60 and all(w >= 60 and h >= 20 for w, h in SIZES)
