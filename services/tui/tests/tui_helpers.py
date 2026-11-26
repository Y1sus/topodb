# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades de prueba de la tui: configuración en disco, app con FakeSession y esperas de Pilot.
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

import pilot_guard
from fake_session import FakeFactory
from tdb_history import HistoryStore
from tdb_tui.app import TdbApp
from tdb_tui.clipboard import Clipboard

pilot_guard.install()

CONNECTIONS = """
schema_version = 4

[[environments]]
name = "local"
color = "#00aa00"
policy = "open"

[[environments]]
name = "production"
color = "#ff0000"
policy = "strict"

[[connections]]
id = "loc"
name = "Local MySQL"
folder = "Local"
engine = "mysql"
host = "127.0.0.1"
port = 3306
user = "root"
environment = "local"
secret_ref = "tdb/loc"

[[connections]]
id = "prod"
name = "Prod PG"
folder = "Production/Clientes"
engine = "postgresql"
host = "10.0.0.5"
port = 5432
user = "app"
database = "ventas"
environment = "production"
secret_ref = "tdb/prod"
"""

POLICIES = """
schema_version = 4

[policies.open]
delete_without_where = "confirm"

[policies.strict]
read_only = true
delete_without_where = "block"
"""


def write_config(directory: Path, connections: str = CONNECTIONS, policies: str = POLICIES) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "connections.toml").write_text(connections, encoding="utf-8")
    (directory / "policies.toml").write_text(policies, encoding="utf-8")
    return directory


def make_store(tmp_path: Path) -> HistoryStore:
    return HistoryStore(tmp_path / "history.sqlite")


def make_app(tmp_path: Path, factory: FakeFactory | None = None, **kwargs: Any) -> TdbApp:
    if "history_store" not in kwargs:
        kwargs["history_store"] = make_store(tmp_path)
    cfg = kwargs.pop("config_path", None) or write_config(tmp_path / "cfg")
    kwargs.setdefault("export_dir", tmp_path / "exports")
    kwargs.setdefault("state_dir", tmp_path / "state")
    kwargs.setdefault("clipboard", Clipboard(env={}))
    return TdbApp(config_path=cfg, session_factory=factory or FakeFactory(), **kwargs)


WAITS_ON_MODAL = ("execute", "export-all")
# Multiplica los topes de espera en máquinas lentas (CI). Solo alarga cuánto se espera un fallo.
SCALE = float(os.environ.get("TDB_TEST_SCALE", "1"))


def _busy(app: TdbApp) -> bool:
    waiting_modal = bool(app._futures)
    return any(
        not w.is_finished and not (waiting_modal and w.name in WAITS_ON_MODAL) for w in app.workers
    )


def _running(app: TdbApp) -> bool:
    """La sesión falsa ejecuta en un hilo que no es un worker: una ejecución en curso también es
    trabajo pendiente, salvo que espere una confirmación o la prueba la retenga a propósito."""
    run = app.run_state
    if run is None or app._futures:
        return False
    session = app.sessions.get(run.conn_id)
    if session is None:
        return False
    cancel = getattr(session, "cancel_event", None)
    if cancel is not None and cancel.is_set():
        return True  # cancelada: ya nada la retiene
    release = getattr(session, "release", None)
    paused = bool(getattr(session, "hold_at", None) or getattr(session, "pause_at", None))
    slow = bool(getattr(session, "latency", 0) or getattr(session, "batch", 0))
    return not (slow or (paused and not (release is not None and release.is_set())))


async def settle(app: TdbApp, pilot, timeout: float = 1.5) -> None:
    """Espera a que terminen los workers y las ejecuciones y se vacíe la cola de mensajes."""
    deadline = time.monotonic() + timeout * SCALE
    for _ in range(2):
        await pilot.pause()
        while _busy(app) or _running(app):
            if time.monotonic() > deadline:
                raise TimeoutError("workers o ejecución sin terminar")
            await asyncio.sleep(0.005)
        await pilot.pause()


async def wait_for(cond, pilot, timeout: float = 1.5) -> None:
    deadline = time.monotonic() + timeout * SCALE
    while not cond():
        if time.monotonic() > deadline:
            raise TimeoutError("condición no cumplida")
        await asyncio.sleep(0.005)
        await pilot.pause()


def notices(app: TdbApp, severity: str | None = None) -> list[str]:
    return [n.message for n in app.notifications_log if severity in (None, n.severity)]


def run(coro) -> Any:
    return asyncio.run(coro)


SIZE = (120, 40)


async def open_conn(app: TdbApp, pilot, conn_id: str = "loc", text: str | None = None):
    """Conecta por la API de la app y deja el editor activo asociado a la conexión."""
    app.connect(conn_id)
    await settle(app, pilot)
    ed = app.active_editor()
    if text is not None:
        ed.text = text
    return ed


async def wait_screen(app: TdbApp, pilot, cls: type, selector: str | None = None):
    """Espera a que la pantalla `cls` esté arriba y, si se pide, con `selector` ya montado."""
    await wait_for(
        lambda: isinstance(app.screen, cls) and (not selector or bool(app.screen.query(selector))),
        pilot,
    )
    await pilot.pause()
    return app.screen


def menu_panels(menu) -> list:
    return [p for p in (menu.root, menu.sub) if p is not None]


def menu_find(menu, key: str) -> tuple[int | None, int]:
    """(índice del padre o None, índice del ítem) de `key` en el menú raíz o en un submenú."""
    for i, item in enumerate(menu.items):
        if item.key == key:
            return None, i
        for j, child in enumerate(item.children):
            if child.key == key:
                return i, j
    raise KeyError(key)


async def menu_choose_keys(app, pilot, key: str) -> None:
    """Elige `key` con el teclado: flechas hasta el ítem, derecha para el submenú y Enter."""
    menu = app.screen
    parent, idx = menu_find(menu, key)
    if parent is not None:
        await menu_walk(pilot, menu.root, parent)
        await pilot.press("right")
        await pilot.pause()
        await menu_walk(pilot, menu.sub, idx)
    else:
        await menu_walk(pilot, menu.root, idx)
    await pilot.press("enter")
    await settle(app, pilot)


def steps_to(panel, index: int) -> int:
    """Cuántas veces hay que pulsar «abajo» para llegar a `index` desde el resalte actual."""
    pos, n = panel.highlighted, len(panel.items)
    for k in range(n + 1):
        if pos == index:
            return k
        pos = (pos if pos is not None else -1) + 1
        while not panel.items[pos % n].selectable:
            pos += 1
        pos %= n
    raise AssertionError(f"no se alcanza el ítem {index} con el teclado")


async def menu_walk(pilot, panel, index: int) -> None:
    k = steps_to(panel, index)
    if k:
        await pilot.press(*["down"] * k)
    assert panel.highlighted == index


async def menu_choose_click(app, pilot, key: str) -> None:
    """Elige `key` con el ratón: clic en el padre (abre el submenú) y clic en el ítem."""
    menu = app.screen
    parent, idx = menu_find(menu, key)
    if parent is not None:
        root = menu.root
        await pilot.click(offset=(root.region.x + 3, root.row_of(parent)))
        await pilot.pause()
        panel, row = menu.sub, idx
    else:
        panel, row = menu.root, idx
    await pilot.click(offset=(panel.region.x + 3, panel.row_of(row)))
    await settle(app, pilot)


async def drag(pilot, selector: str, to: tuple[int, int], *, release: bool = True) -> None:
    """Arrastra un divisor con el ratón (abajo, mover, arriba) hasta la celda `to` de pantalla."""
    await pilot.mouse_down(selector)
    await pilot.hover(offset=to)
    if release:
        await pilot.mouse_up(offset=to)
    await pilot.pause()


def tree_find(tree, name):
    """Primer nodo del árbol cuyo `NodeData.name` es `name` (búsqueda en profundidad)."""
    stack = list(tree.root.children)
    while stack:
        node = stack.pop()
        if node.data and node.data.name == name:
            return node
        stack.extend(node.children)
    return None


async def settle_data(app, pilot, timeout: float = 3.0) -> None:
    """Como `settle`, pero espera también el cierre de la ejecución lateral y de las cargas.

    El hilo de la sesión termina fuera de los workers de Textual: sin esto, bajo carga, `settle`
    puede volver antes de que la pestaña de datos reciba su página.
    """
    await settle(app, pilot, timeout)
    await wait_for(
        lambda: app.run_state is None and not any(t.loading for t in app.data_panel.tabs),
        pilot,
        timeout,
    )
    await settle(app, pilot, timeout)


GATE_FULL = bool(os.environ.get("TDB_GATE_FULL"))


def gate_sample(seq, keep):
    """Puerta de commit: solo los primeros `keep`; con TDB_GATE_FULL=1 (gate.sh --full) todos."""
    items = list(seq)
    return items if GATE_FULL else items[:keep]


async def click_when_idle(app, pilot, selector, timeout: float = 2.0):
    """Clic en un botón que ya se pulsó hace poco: Textual ignora clics mientras dura `-active`."""
    widget = app.screen.query_one(selector) if isinstance(selector, str) else selector
    await wait_for(lambda: not widget.has_class("-active"), pilot, timeout)
    return await pilot.click(selector)
