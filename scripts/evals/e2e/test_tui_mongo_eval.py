# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval real de MongoDB con la tui real (Pilot), sesión real, driver real y el Mongo de Docker.
# ruff: noqa: S105, S106, S608
from __future__ import annotations

import asyncio
import csv
import json
import sqlite3
import stat
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("tdb_tui")
import keyring.core  # noqa: E402
from keyring import set_keyring  # noqa: E402
from tdb_config import Config, save, save_policies  # noqa: E402
from tdb_contracts import Connection, Environment, SecretRef  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from tdb_tui import app as tui_app  # noqa: E402
from tdb_tui import autocomplete as tui_complete  # noqa: E402
from tdb_tui import explain as tui_explain  # noqa: E402
from tdb_tui.app import TdbApp  # noqa: E402
from tdb_tui.widgets import ConnectionTree  # noqa: E402
from textual.widgets import Checkbox  # noqa: E402
from tui_exit_helpers import COLORS, POLICIES, Card, MemoryKeyring, TripwireKeyring, tui  # noqa: E402

pytestmark = pytest.mark.eval

ENGINE = "mongodb"
PASSWORD = "tdb_test_pw"
WRONG = "wrong_pw_mgt_7c1e"
SAVED = "Contraseña guardada en el llavero"
LOCAL, DEVELOP, PROD = "mongodb-local", "mongodb-develop", "mongodb-production"
BIG_DOCS = 50_000
X_DOCS = 30
CANARY_DOCS = 20
CANCEL_MAX_S = 20.0
IGNORED_ERRORS = ("bloqueada por la política",)
NO_DIFF = "no aplica a MongoDB"
HEAVY_STREAM = (
    "db.mgt_big.aggregate([{$lookup: {from: 'mgt_big', let: {n: '$n'}, as: 'x', pipeline: ["
    "{$match: {$expr: {$ne: ['$n', '$$n']}}}, {$group: {_id: null, c: {$sum: 1}}}]}}], "
    "{allowDiskUse: true})"
)
DB_CORE = {"getCollectionNames", "getSiblingDB", "runCommand", "createCollection"}
COLL_CORE = {
    "find",
    "findOne",
    "aggregate",
    "countDocuments",
    "insertOne",
    "insertMany",
    "updateOne",
    "updateMany",
    "deleteOne",
    "deleteMany",
    "createIndex",
    "explain",
}


def run(coro):
    return asyncio.run(coro)


async def off(fn, *args):
    return await asyncio.to_thread(fn, *args)


@pytest.fixture(scope="module", autouse=True)
def _keyring_tripwire():
    old = keyring.core._keyring_backend
    TripwireKeyring.calls = 0
    set_keyring(TripwireKeyring())
    yield
    keyring.core._keyring_backend = old


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("TDB_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture(scope="module")
def mdb(mongo_client: Any):
    """Base propia con `mgt_x` (30), `mgt_big` (50 000) y `mgt_canary` (20, se resiembra)."""
    name = f"mgt_db_{uuid.uuid4().hex[:8]}"
    db = mongo_client[name]
    db["mgt_x"].insert_many(
        [{"_id": i, "n": i, "s": f"fila-{i}", "tag": "ab"[i % 2]} for i in range(X_DOCS)]
    )
    for start in range(0, BIG_DOCS, 10_000):
        db["mgt_big"].insert_many(
            [{"_id": i, "n": i, "s": f"fila-{i}"} for i in range(start, start + 10_000)],
            ordered=False,
        )

    def reset_canary() -> None:
        db["mgt_canary"].drop()
        db["mgt_canary"].insert_many([{"_id": i, "k": i % 4} for i in range(CANARY_DOCS)])
        db["mgt_out"].drop()

    reset_canary()
    yield SimpleNamespace(name=name, db=db, reset_canary=reset_canary, client=mongo_client)
    mongo_client.drop_database(name)


def write_mongo_config(directory: Path, eval_env: Any, port: int, database: str) -> None:
    ssh = {
        "kind": "ssh",
        "ssh": {
            "host": eval_env.host,
            "port": eval_env.bastion_port,
            "user": "tunnel",
            "identity_file": eval_env.key_plain,
        },
    }

    def conn(env: str, host: str, port_: int, tunnel: dict | None) -> Connection:
        cid = f"{ENGINE}-{env}"
        data = {
            "id": cid,
            "name": f"{ENGINE} {env}",
            "folder": env.capitalize(),
            "engine": ENGINE,
            "host": host,
            "port": port_,
            "user": "tdb_test",
            "database": database,
            "environment": env,
            "secret_ref": f"tdb/tui-{cid}",
        }
        if tunnel is not None:
            data["tunnel"] = tunnel
        return Connection.from_dict(data)

    conns = (
        conn("local", eval_env.host, port, None),
        conn("develop", eval_env.host, port, None),
        conn("production", "mongodb", 27017, ssh),
    )
    envs = tuple(Environment(e, COLORS[e], e) for e in ("local", "develop", "production"))
    save(directory / "connections.toml", Config(envs, conns))
    save_policies(directory / "policies.toml", POLICIES)


@pytest.fixture
def ctx(tmp_path, eval_env, mongo_port, mdb, caplog):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_mongo_config(cfg, eval_env, mongo_port, mdb.name)
    mdb.reset_canary()
    return SimpleNamespace(cfg=cfg, eval_env=eval_env, tmp=tmp_path, caplog=caplog, mdb=mdb)


def open_tui(ctx, **kw):
    return tui(ctx.cfg, ctx.eval_env, PASSWORD, ctx.caplog, ctx.tmp, engine=ENGINE, **kw)


def open_prompt_tui(ctx, store):
    return open_tui(ctx, prompt=True, store=store, default_store=True)


# ------------------------------------------------------------------ ayudas


async def soft_until(t, cond, timeout: float) -> bool:
    """Espera una condición sin lanzar: el sabotaje debe fallar una métrica, no solo un tiempo."""
    try:
        await t.until(cond, timeout, "condición blanda")
    except AssertionError:
        return False
    return True


async def click_yes(t, button: str = "#yes", *, closes_to: str | None = "Screen") -> None:
    await t.until(lambda: t.screen_name() == "ChoiceModal", 15, "modal de elección")
    await t.click(button)
    await t.until(
        lambda: t.screen_name() == (closes_to or t.screen_name()) != "ChoiceModal",
        10,
        "cierre del modal",
    )


async def settle(t, seconds: float = 0.5) -> None:
    await t.sleep(seconds)
    await t.until(lambda: t.app.run_state is None and t.app.export_state is None, 30, "reposo")


async def connect_with_prompt(t, cid: str, password: str, *, remember: bool):
    await t.select_conn_in_tree(cid)
    since = t.mark()
    await t.press("enter")
    await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal de contraseña")
    await t.type(password)
    if remember:
        await t.pilot.click("#remember")
        assert t.app.screen.query_one("#remember", Checkbox).value, "casilla sin marcar"
        await t.pilot.click("#ok")
    else:
        await t.press("enter")
    await t.until(lambda: cid in t.app.sessions, 60, "sesión")
    await t.until(lambda: "| ready" in t.status(), 30, "READY")
    return since


def history_entries(tmp: Path) -> list[tuple[str, str, str, int]]:
    """Lee el .sqlite real del historial: (outcome, ambiente, texto, confirmada) en orden."""
    path = tmp / "history.sqlite"
    if not path.exists():
        return []
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        return con.execute(
            "SELECT outcome, environment, text, confirmed FROM entries ORDER BY id"
        ).fetchall()
    finally:
        con.close()


def server_collections(mdb) -> list[str]:
    return sorted(mdb.db.list_collection_names())


def heavy_active(mdb) -> int:
    stages = [
        {"$currentOp": {"allUsers": True}},
        {"$match": {"ns": f"{mdb.name}.mgt_big", "command.aggregate": "mgt_big"}},
    ]
    return len(list(mdb.client.admin.aggregate(stages)))


def canary_state(mdb) -> list[tuple[int, int]]:
    return sorted((d["_id"], d["k"]) for d in mdb.db["mgt_canary"].find({}) if "z" not in d)


def col(t, name: str) -> int:
    return t.table_columns().index(name)


# ------------------------------------------------------------------ 1. conectar, árbol, F5 y F8


async def scenario_tree_and_pages(ctx) -> Card:
    card = Card()
    mdb = ctx.mdb
    ref = SecretRef(f"tdb/tui-{LOCAL}")
    store = SecretStore(MemoryKeyring())
    real = await off(server_collections, mdb)
    card.ok("fixture_collections", real == ["mgt_big", "mgt_canary", "mgt_x"])
    async with open_prompt_tui(ctx, store) as t:
        since = await connect_with_prompt(t, LOCAL, PASSWORD, remember=True)
        await t.notice(SAVED, since, 20)
        saved = store.get(ref)
        card.ok("remembered_after_connect", saved is not None and saved.reveal() == PASSWORD)
        card.num("one_prompt", len(t.prompts), "==", 1)
        card.ok("session_is_mongodb", t.app.sessions[LOCAL].connection.engine.value == ENGINE)
        card.ok("editor_bound_to_mongo", t.editor is not None and t.editor.conn_id == LOCAL)
        card.ok("editor_is_javascript", t.editor.language == "javascript")

        # árbol: base -> colecciones -> campos
        conn_node = t.app.ctree.conn_node(LOCAL)
        card.ok(
            "tree_lists_the_database",
            # por nombre y no por etiqueta: la base en uso lleva «● » delante
            await soft_until(
                t, lambda: any(c.data.name == mdb.name for c in conn_node.children), 20
            ),
        )
        db_node = next((c for c in conn_node.children if c.data.name == mdb.name), None)
        if db_node is not None:
            since = t.mark()
            db_node.expand()
            msg = await t.notice(f"colecciones en {mdb.name}", since, 20)
            card.ok("tree_says_collections", f"{len(real)} colecciones" in msg)
            card.ok(
                "tree_lists_exact_collections",
                sorted(c.data.name for c in db_node.children) == real,
            )
            x_node = next((c for c in db_node.children if c.data.name == "mgt_x"), None)
            if x_node is not None:
                since = t.mark()
                x_node.expand()
                msg = await t.notice("campos en mgt_x", since, 20)
                fields = sorted(
                    leaf.data.name
                    for group in x_node.children
                    if group.data.group == "columns"
                    for leaf in group.children
                )
                card.ok("tree_says_fields", "campos" in msg)
                card.ok("tree_lists_exact_fields", fields == ["_id", "n", "s", "tag"])

        # F5 con limit(5): cinco documentos reales y sin más páginas
        await t.set_script("db.mgt_x.find({}).limit(5)", typed=False)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        want = [str(d["_id"]) for d in mdb.db["mgt_x"].find({}).limit(5)]
        cells = t.table_cells()
        idx = col(t, "_id") if "_id" in t.table_columns() else 0
        card.num("f5_limit_rows", len(cells), "==", 5)
        card.ok("f5_limit_ids_match_server", [c[idx] for c in cells] == want)
        card.ok("f5_limit_has_no_more", not t.app.results.has_more)
        since = t.mark()
        await t.press("f8")
        await t.notice("No hay más páginas", since, 10)
        card.ok("f8_without_more_says_so", True)

        # F8 sobre 50 000 documentos: 200 -> 400 con _id exactos
        await t.set_script("db.mgt_big.find({}).sort({_id: 1})", typed=False)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.num("first_page_rows", len(t.app.results.rows), "==", 200)
        card.ok("first_page_has_more", t.app.results.has_more)
        since = t.mark()
        await t.press("f8")
        paged = await soft_until(t, lambda: len(t.app.results.rows) > 200, 30)
        card.ok("f8_appended_a_page", paged)
        if paged:
            await t.notice("Página cargada: +200 filas, 400 en total", since, 10)
        await t.wait_idle()
        idx = col(t, "_id")
        ids = [str(r[idx]) for r in t.app.results.rows]
        card.num("rows_after_f8", len(ids), "==", 400)
        card.ok("f8_ids_exact_and_ordered", ids == [str(i) for i in range(400)])
        card.ok("f8_still_has_more", t.app.results.has_more)
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()

    # la contraseña recordada se reutiliza sin preguntar
    async with open_prompt_tui(ctx, store) as t:
        await t.select_conn_in_tree(LOCAL)
        await t.press("enter")
        await t.until(lambda: LOCAL in t.app.sessions, 60, "sesión sin prompt")
        await t.until(lambda: "| ready" in t.status(), 30, "READY sin prompt")
        card.num("prompts_on_reopen", len(t.prompts), "==", 0)
        await t.quit()
    return card


@pytest.mark.timeout(300)
def test_tui_mongo_connect_tree_f5_f8(ctx, record):
    card = run(scenario_tree_and_pages(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check("tui_mongo_tree_pages", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 2. EXPLAIN


async def scenario_explain_production(ctx) -> Card:
    card = Card()
    mdb = ctx.mdb
    wipe = "db.mgt_canary.deleteMany({})"
    async with open_tui(ctx, envs=("production",)) as t:
        await t.open_connection(PROD)
        card.ok("tunnel_session_ready", t.app.sessions[PROD].state.value == "ready")

        await t.set_script("db.mgt_x.find({n: 3})", typed=False)
        since = await t.run_key("f7")
        await t.result_loaded(since)
        source = t.app.results.source
        cols = t.table_columns()
        card.ok(
            "f7_wraps_query_planner", source is not None and 'explain("queryPlanner")' in source[1]
        )
        card.ok("f7_plan_has_query_planner", "queryPlanner" in cols)
        card.ok("f7_plan_has_no_execution_stats", "executionStats" not in cols)
        cells = t.table_cells()
        card.ok("f7_plan_names_the_collection", any("mgt_x" in c for r in cells for c in r))
        card.ok("f7_no_modal", t.screen_name() == "Screen")

        since = t.mark()
        await t.press("shift+f7")
        await click_yes(t)
        await t.notice("Ejecución completada", since, 60)
        await t.wait_idle()
        await t.result_loaded(since)
        source = t.app.results.source
        cols = t.table_columns()
        card.ok(
            "shift_f7_wraps_execution_stats", source is not None and "executionStats" in source[1]
        )
        card.ok("shift_f7_plan_has_execution_stats", "executionStats" in cols)
        stats = t.table_cells()[0][cols.index("executionStats")] if "executionStats" in cols else ""
        card.ok("shift_f7_stats_report_one_returned", '"nReturned": 1' in stats.replace("'", '"'))
        card.ok("shift_f7_stats_read_the_collection", mdb.db["mgt_x"].count_documents({}) == X_DOCS)

        await settle(t)
        base = await off(history_entries, ctx.tmp)
        card.num("history_after_two_explains", len(base), "==", 2)
        card.ok("history_both_completed", [e[0] for e in base] == ["completed", "completed"])

        # F7 y shift+F7 sobre un deleteMany({}) bloqueado: se rechaza y no ensucia el historial
        await t.set_script(wipe, typed=False)
        for key in ("f7", "shift+f7"):
            since = t.mark()
            await t.press(key)
            await t.notice("EXPLAIN no aplica", since, 20)
            await t.sleep(0.5)
            card.ok(f"{key}_blocked_write_no_modal", t.screen_name() == "Screen")
            card.ok(f"{key}_blocked_write_started_nothing", t.app.run_state is None)
        await settle(t)
        after = await off(history_entries, ctx.tmp)
        card.num("history_unchanged_by_rejected_explain", len(after), "==", len(base))
        card.num("no_false_blocked_entries", sum(e[0] == "blocked" for e in after), "==", 0)
        card.num(
            "canary_intact_after_rejected_explain",
            await off(mdb.db["mgt_canary"].count_documents, {}),
            "==",
            CANARY_DOCS,
        )

        # control positivo: el F5 real sí queda BLOCKED, una sola vez
        since = t.mark()
        await t.press("f5")
        await t.until(lambda: t.screen_name() == "BlockedModal", 20, "bloqueo del guardia")
        await t.click("#close")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del bloqueo")
        await settle(t)
        card.ok(
            "f5_blocked_notice",
            any("bloqueada por la política" in m for m in t.notices(since, "error")),
        )
        card.num(
            "canary_intact_after_blocked_f5",
            await off(mdb.db["mgt_canary"].count_documents, {}),
            "==",
            CANARY_DOCS,
        )
        card.merge_audit(t.audit(allowed_errors=(*IGNORED_ERRORS, "EXPLAIN")))
        await t.quit()
    final = await off(history_entries, ctx.tmp)
    card.num("sqlite_total_entries", len(final), "==", 3)
    card.ok(
        "sqlite_exactly_one_blocked_and_it_is_the_f5",
        [(e[0], e[2]) for e in final if e[0] == "blocked"] == [("blocked", wipe)],
    )
    card.ok(
        "sqlite_explains_are_the_wrapped_texts",
        [e[2] for e in final if e[0] == "completed"]
        == [
            'db.mgt_x.find({n: 3}).explain("queryPlanner")',
            'db.mgt_x.find({n: 3}).explain("executionStats")',
        ],
    )
    card.ok("sqlite_environment_production", {e[1] for e in final} == {"production"})
    return card


@pytest.mark.timeout(300)
def test_tui_mongo_explain_by_ui_and_history(ctx, record):
    card = run(scenario_explain_production(ctx))
    record.check("tui_mongo_explain_production", card.metrics, card.thresholds)


WRITES = (
    "db.mgt_canary.insertOne({_id: 999, k: 9})",
    "db.mgt_canary.updateMany({}, {$set: {z: 1}})",
    "db.mgt_canary.deleteMany({})",
    "db.mgt_canary.drop()",
    "db.mgt_canary.aggregate([{$out: 'mgt_out'}])",
    "db.mgt_canary.findOne({})",
)


async def scenario_explain_rejects_writes(ctx) -> Card:
    card = Card()
    mdb = ctx.mdb
    before = await off(canary_state, mdb)
    async with open_tui(ctx, envs=("local",)) as t:
        await t.open_connection(LOCAL)
        for i, text in enumerate(WRITES):
            for key in ("f7", "shift+f7"):
                await t.set_script(text, typed=False)
                since = t.mark()
                await t.press(key)
                await t.notice("EXPLAIN no aplica", since, 20)
                await t.sleep(0.4)
                tag = f"w{i}_{key.replace('+', '_')}"
                card.ok(f"{tag}_started_nothing", t.app.run_state is None)
                card.ok(f"{tag}_no_modal", t.screen_name() == "Screen")
        await settle(t)
        card.num(
            "canary_docs_unchanged",
            await off(mdb.db["mgt_canary"].count_documents, {}),
            "==",
            CANARY_DOCS,
        )
        card.ok("canary_content_unchanged", await off(canary_state, mdb) == before)
        card.num(
            "canary_no_new_field",
            await off(mdb.db["mgt_canary"].count_documents, {"z": 1}),
            "==",
            0,
        )
        card.ok("out_collection_not_created", "mgt_out" not in await off(server_collections, mdb))
        card.ok("session_ready", t.app.sessions[LOCAL].state.value == "ready")
        card.merge_audit(t.audit(allowed_errors=("EXPLAIN",)))
        await t.quit()
    entries = await off(history_entries, ctx.tmp)
    card.num("history_empty_after_rejections", len(entries), "==", 0)
    return card


@pytest.mark.timeout(300)
def test_tui_mongo_explain_rejects_writes_without_touching_data(ctx, record):
    card = run(scenario_explain_rejects_writes(ctx))
    record.check("tui_mongo_explain_writes", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 3. autocompletado


async def scenario_complete(ctx, *, release_after: float = 0.8) -> Card:
    card = Card()
    mdb = ctx.mdb
    real = await off(server_collections, mdb)
    async with open_tui(ctx, envs=("local",)) as t:
        await t.open_connection(LOCAL)
        ctl = t.app.completion
        cat = ctl.catalog_for(LOCAL)
        card.ok("catalog_attached", cat is not None)
        await t.set_script("", typed=False)

        # db. -> colecciones y métodos de base reales
        since = t.mark()
        await t.type("db.")
        opened = await soft_until(t, lambda: ctl.is_open, 30)
        card.ok("db_dot_opens_popup", opened)
        # el catálogo llega después de abrir la ventana: se espera a que traiga las colecciones
        await soft_until(
            t, lambda: ctl.is_open and set(real) <= {c.label for c in ctl.popup.items}, 30
        )
        labels = {c.label for c in ctl.popup.items} if ctl.is_open else set()
        card.ok("db_dot_lists_every_collection", set(real) <= labels)
        card.ok("db_dot_lists_database_methods", DB_CORE <= labels)
        card.ok("db_dot_labels_unique", opened and len(labels) == len(ctl.popup.items))

        # db.mgt_x. -> métodos de colección
        await t.type("mgt_x.")
        await t.until(lambda: ctl.is_open, 10, "ventana tras mgt_x.")
        labels = {c.label for c in ctl.popup.items}
        card.ok("collection_dot_lists_collection_methods", COLL_CORE <= labels)
        card.ok("collection_dot_hides_database_names", not (set(real) & labels))
        await t.type("find")
        await t.until(lambda: ctl.is_open, 10, "ventana filtrada")
        top = [c.label for c in ctl.popup.items]
        card.ok(
            "typing_filters_to_find_family",
            top[:1] == ["find"] and all("find" in x.lower() for x in top),
        )
        await t.press("tab")
        await t.sleep(0.3)
        card.ok("tab_inserted_find", t.editor.text == "db.mgt_x.find" and not ctl.is_open)
        await t.type("({}).limit(2)")
        card.ok("completed_text_is_a_statement", t.editor.text == "db.mgt_x.find({}).limit(2)")
        since_run = await t.run_key("f5")
        await t.result_loaded(since_run)
        card.num("completed_statement_ran", len(t.table_cells()), "==", 2)
        card.num("catalog_failed_keys", len(cat._failed), "==", 0)
        card.ok(
            "no_catalog_load_warning",
            not any("No se pudieron cargar sugerencias" in m for m in t.notices(since)),
        )

        # carga del catálogo en vuelo: F5 espera y no da «Sesión ocupada»
        session = t.app.sessions[LOCAL]
        cat.invalidate()
        ctl.close()
        await t.set_script("", typed=False)
        gate, entered = threading.Event(), threading.Event()
        real_op = session._op

        def slow_op(fn):
            def slowed(driver):
                entered.set()
                gate.wait(15)
                return fn(driver)

            return real_op(slowed)

        session._op = slow_op
        try:
            await t.type("db.")
            card.ok("load_started", await soft_until(t, entered.is_set, 20))
            card.ok("load_is_in_flight", bool(cat._inflight) and bool(session._op_busy))
            t.editor.text = "db.mgt_x.countDocuments({})"
            await t.pilot.pause()
            ctl.close()
            since = t.mark()
            await t.press("f5")
            await t.sleep(release_after)
            card.ok("f5_waits_while_load_runs", not gate.is_set() and t.app.run_state is not None)
            gate.set()
            finished = await soft_until(t, lambda: t.app.run_state is None, 30)
            await t.sleep(0.5)
            card.ok("run_finished", finished)
            card.ok(
                "no_busy_session_notice",
                not any("Sesión ocupada" in m for m in t.notices(since)),
            )
            card.ok(
                "f5_completed_after_load",
                any("Ejecución completada" in m for m in t.notices(since)),
            )
            await t.wait_idle()
            card.ok("count_is_exact", t.table_cells() == [(str(X_DOCS),)])
        finally:
            gate.set()
            session._op = real_op
        card.ok("session_ready_after_race", session.state.value == "ready")
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.timeout(300)
def test_tui_mongo_autocomplete_real_metadata_and_serialized_load(ctx, record):
    card = run(scenario_complete(ctx))
    record.check("tui_mongo_complete", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 4. exportar todo


async def open_export(t, fmt: str, path: Path) -> None:
    await t.press("ctrl+shift+e")
    await t.until(lambda: t.screen_name() == "ExportAllModal", 15, "modal de exportar")
    if fmt != "csv":
        await t.click(f"#ea-{fmt}")
        await t.until(lambda: t.app.screen.fmt == fmt, 10, "formato elegido")
    t.app.screen.query_one("#ea-path").value = str(path)


async def scenario_export(ctx, *, cancel_wait: float = 60.0) -> Card:
    card = Card()
    mdb = ctx.mdb
    out = ctx.tmp / "salida"
    out.mkdir()
    nd_path, csv_path, heavy_path = out / "todo.ndjson", out / "todo.csv", out / "pesado.csv"
    async with open_tui(ctx, envs=("local",)) as t:
        await t.open_connection(LOCAL)
        await t.set_script("db.mgt_big.find({}).sort({_id: 1})", typed=False)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.ok("first_page_is_partial", t.app.results.has_more)

        await open_export(t, "ndjson", nd_path)
        since = t.mark()
        await t.click("#ea-ok")
        done = await t.notice("Exportado ", since, 180)
        await t.until(lambda: t.app.export_state is None, 30, "fin de la exportación")
        card.ok(
            "ndjson_notice_has_path_and_rows", str(nd_path) in done and f"{BIG_DOCS} filas" in done
        )
        lines = nd_path.read_text(encoding="utf-8").splitlines()
        card.num("ndjson_lines", len(lines), "==", BIG_DOCS)
        objs = [json.loads(x) for x in lines]
        card.ok("ndjson_ids_exact", [o["_id"] for o in objs] == list(range(BIG_DOCS)))
        card.ok("ndjson_fields_exact", all(o["s"] == f"fila-{o['n']}" for o in objs))
        card.ok("ndjson_mode_600", oct(stat.S_IMODE(nd_path.stat().st_mode)) == "0o600")

        await open_export(t, "csv", csv_path)
        since = t.mark()
        await t.click("#ea-ok")
        done = await t.notice("Exportado ", since, 180)
        await t.until(lambda: t.app.export_state is None, 30, "fin de la exportación csv")
        with csv_path.open(newline="", encoding="utf-8") as fh:
            table = list(csv.reader(fh))
        card.ok("csv_header", table[0] == ["_id", "n", "s"])
        card.num("csv_rows", len(table) - 1, "==", BIG_DOCS)
        card.ok("csv_ids_exact", [r[0] for r in table[1:]] == [str(i) for i in range(BIG_DOCS)])
        card.ok(
            "no_temp_after_exports",
            sorted(p.name for p in out.iterdir()) == ["todo.csv", "todo.ndjson"],
        )
        card.ok("session_ready_after_export", t.app.sessions[LOCAL].state.value == "ready")

        # Esc sobre un aggregate pesado: el primer lote llega y la exportación avanza lento
        await t.set_script(HEAVY_STREAM, typed=False)
        idle_ops = await off(heavy_active, mdb)
        since = await t.run_key("f5", timeout=180)
        await t.result_loaded(since)
        await open_export(t, "csv", heavy_path)
        await t.click("#ea-ok")
        await t.until(
            lambda: t.app.export_state is not None and t.app.export_state.handle is not None,
            90,
            "exportación pesada iniciada",
        )
        running = False
        for _ in range(240):
            if await off(heavy_active, mdb) > idle_ops:
                running = True
                break
            await t.sleep(0.25)
        card.ok("heavy_aggregate_running_on_server", running)
        card.ok("status_shows_exporting", "exportando" in t.status())
        since = t.mark()
        t0 = time.monotonic()
        await t.press("escape")
        got = await soft_until(
            t, lambda: any("Exportación cancelada" in m for m in t.notices(since)), cancel_wait
        )
        card.ok("cancel_notice_shown", got)
        ended = await soft_until(t, lambda: t.app.export_state is None, cancel_wait)
        card.ok("export_state_cleared", ended)
        card.num("seconds_esc_to_finish", round(time.monotonic() - t0, 2), "<", CANCEL_MAX_S)
        card.ok("no_done_notice", not any("Exportado " in m for m in t.notices(since)))
        card.ok("heavy_target_not_created", not heavy_path.exists())
        card.ok(
            "no_residual_files",
            sorted(p.name for p in out.iterdir()) == ["todo.csv", "todo.ndjson"],
        )
        gone = False
        for _ in range(80):
            if await off(heavy_active, mdb) <= idle_ops:
                gone = True
                break
            await t.sleep(0.25)
        card.ok("server_aggregate_gone_after_esc", gone)
        card.ok("session_ready_after_cancel", t.app.sessions[LOCAL].state.value == "ready")
        await t.set_script("db.mgt_x.countDocuments({})", typed=False)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.ok("session_usable_after_cancel", t.table_cells() == [(str(X_DOCS),)])
        card.merge_audit(t.audit())
        await t.quit()
    card.num("temp_files_anywhere", len(list(ctx.tmp.glob("**/.tdb-export-*"))), "==", 0)
    return card


@pytest.mark.timeout(500)
def test_tui_mongo_export_all_and_esc_on_heavy_aggregate(ctx, record):
    card = run(scenario_export(ctx))
    record.check("tui_mongo_export", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 5. comparar esquemas


async def scenario_diff(ctx) -> Card:
    card = Card()
    async with open_tui(ctx, envs=("local",)) as t:
        await t.open_connection(LOCAL)
        since = t.mark()
        await t.press("ctrl+shift+d")
        msg = await t.notice(NO_DIFF, since, 15)
        await t.sleep(0.5)
        card.ok("notice_says_not_applicable", "Comparar esquemas" in msg)
        card.ok("notice_is_warning", any(NO_DIFF in m for m in t.notices(since, "warning")))
        card.ok("no_pick_screen", t.screen_name() == "Screen")
        card.ok("nothing_running", t.app.run_state is None and t.app.export_state is None)
        card.ok("session_ready", t.app.sessions[LOCAL].state.value == "ready")
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.timeout(200)
def test_tui_mongo_schema_diff_is_not_applicable(ctx, record):
    card = run(scenario_diff(ctx))
    record.check("tui_mongo_diff", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 6. guardia en producción


async def run_f5_expect_modal(t, modal: str) -> None:
    await t.press("f5")
    await t.until(lambda: t.screen_name() == modal, 30, modal)


async def scenario_guard(ctx) -> Card:
    card = Card()
    mdb = ctx.mdb
    wipe, some = "db.mgt_canary.deleteMany({})", "db.mgt_canary.deleteMany({k: 3})"
    full = await off(canary_state, mdb)
    async with open_tui(ctx, envs=("production",)) as t:
        await t.open_connection(PROD)

        # deleteMany({}) en producción: bloqueado, sin efecto
        await t.set_script(wipe, typed=False)
        since = t.mark()
        await run_f5_expect_modal(t, "BlockedModal")
        await t.click("#close")
        await t.until(lambda: t.screen_name() == "Screen", 10, "cierre del bloqueo")
        card.ok(
            "blocked_notice",
            any("bloqueada por la política" in m for m in t.notices(since, "error")),
        )
        card.ok("blocked_nothing_deleted", await off(canary_state, mdb) == full)

        # deleteMany({k: 3}): confirma el guardia; Esc no borra
        await t.set_script(some, typed=False)
        since = t.mark()
        await run_f5_expect_modal(t, "ConfirmRunModal")
        listing = str(t.app.screen.query_one("#list").render())
        card.ok("confirm_lists_the_delete", "deleteMany" in listing)
        card.ok("nothing_deleted_before_confirm", await off(canary_state, mdb) == full)
        await t.press("escape")
        await t.notice("Ejecución cancelada", since, 20)
        await t.wait_idle()
        card.ok("declined_nothing_deleted", await off(canary_state, mdb) == full)

        since = t.mark()
        await run_f5_expect_modal(t, "ConfirmRunModal")
        await t.click("#confirm")
        await t.notice("Ejecución completada", since, 60)
        await t.wait_idle()
        left = await off(canary_state, mdb)
        threes = sum(1 for _, k in full if k == 3)
        card.num("deleted_exactly_matching", len(full) - len(left), "==", threes)
        card.ok("remaining_are_exactly_the_others", left == [x for x in full if x[1] != 3])
        card.ok("session_ready_after_delete", t.app.sessions[PROD].state.value == "ready")
        card.merge_audit(t.audit(allowed_errors=IGNORED_ERRORS))
        await t.quit()
    entries = await off(history_entries, ctx.tmp)
    card.ok(
        "sqlite_outcomes",
        [(e[0], e[2]) for e in entries]
        == [("blocked", wipe), ("declined", some), ("completed", some)],
    )
    card.ok("sqlite_confirmed_flag", [e[3] for e in entries] == [0, 0, 1])

    # develop: deleteMany({}) pide confirmación (no bloquea); con ella borra todo
    await off(mdb.reset_canary)
    # estado aparte: «recordar la sesión» restauraría la consola de producción en la barra
    async with open_tui(ctx, envs=("develop",), state_dir=ctx.tmp / "state-develop") as t:
        await t.open_connection(DEVELOP)
        await t.set_script(wipe, typed=False)
        since = t.mark()
        await run_f5_expect_modal(t, "ConfirmRunModal")
        await t.press("escape")
        await t.notice("Ejecución cancelada", since, 20)
        await t.wait_idle()
        card.num(
            "develop_declined_keeps_docs",
            await off(mdb.db["mgt_canary"].count_documents, {}),
            "==",
            CANARY_DOCS,
        )
        since = t.mark()
        await run_f5_expect_modal(t, "ConfirmRunModal")
        await t.click("#confirm")
        await t.notice("Ejecución completada", since, 60)
        await t.wait_idle()
        card.num(
            "develop_confirmed_deleted_all",
            await off(mdb.db["mgt_canary"].count_documents, {}),
            "==",
            0,
        )
        card.merge_audit(t.audit())
        await t.quit()
    return card


@pytest.mark.timeout(300)
def test_tui_mongo_guard_delete_many_production_and_develop(ctx, record):
    card = run(scenario_guard(ctx))
    record.check("tui_mongo_guard", card.metrics, card.thresholds)


# ------------------------------------------------------------------ 7. contraseña rotada


async def scenario_rotated(ctx) -> Card:
    card = Card()
    ref = SecretRef(f"tdb/tui-{LOCAL}")
    store = SecretStore(MemoryKeyring())
    store.set(ref, WRONG)
    async with open_prompt_tui(ctx, store) as t:
        t.extra_secrets.append(WRONG)
        await t.select_conn_in_tree(LOCAL)
        since = t.mark()
        await t.press("enter")
        await t.until(lambda: t.screen_name() == "PasswordModal", 60, "modal tras rechazo")
        rejected = await t.notice("La contraseña guardada fue rechazada", since, 10)
        card.ok(
            "rejected_notice_is_warning", any(rejected in m for m in t.notices(since, "warning"))
        )
        card.num("prompts_after_rejection", len(t.prompts), "==", 1)
        card.ok("old_secret_kept_until_new_one_works", store.get(ref).reveal() == WRONG)
        await t.type(PASSWORD)
        await t.pilot.click("#remember")
        await t.pilot.click("#ok")
        await t.until(lambda: LOCAL in t.app.sessions, 60, "sesión con la nueva")
        await t.until(lambda: "| ready" in t.status(), 30, "READY")
        await t.notice(SAVED, since, 20)
        stored = store.get(ref)
        card.ok("store_updated_to_new_password", stored is not None and stored.reveal() == PASSWORD)
        card.num("one_prompt_total", len(t.prompts), "==", 1)
        await t.set_script("db.mgt_x.countDocuments({})", typed=False)
        since = await t.run_key("f5")
        await t.result_loaded(since)
        card.ok("session_usable_with_new_password", t.table_cells() == [(str(X_DOCS),)])
        card.merge_audit(t.audit())
        await t.quit()
    async with open_prompt_tui(ctx, store) as t:
        await t.select_conn_in_tree(LOCAL)
        await t.press("enter")
        await t.until(lambda: LOCAL in t.app.sessions, 60, "sesión sin prompt")
        await t.until(lambda: "| ready" in t.status(), 30, "READY sin prompt")
        card.num("prompts_on_reopen", len(t.prompts), "==", 0)
        await t.quit()
    return card


@pytest.mark.timeout(300)
def test_tui_mongo_rotated_stored_password_reprompts(ctx, record):
    card = run(scenario_rotated(ctx))
    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    record.check("tui_mongo_rotated", card.metrics, card.thresholds)


# ------------------------------------------------------------------ meta-eval: sabotaje


@pytest.mark.timeout(900)
def test_tui_mongo_detects_sabotage(ctx, record, monkeypatch):
    """Sabotajes en la propia tui; cada escenario debe incumplir al menos un umbral."""
    detected: dict[str, int] = {}

    def failing(factory) -> list[str]:
        try:
            card = run(factory())
        except AssertionError as exc:
            return [f"timeout/aserción: {exc}"]
        return card.failures()

    def sub_ctx(name: str):
        d = ctx.tmp / name
        d.mkdir()
        ctx.mdb.reset_canary()
        return SimpleNamespace(**{**vars(ctx), "tmp": d})

    # 1) la selección de EXPLAIN usa plan(): deja entradas BLOCKED falsas
    orig_pick = tui_explain.pick_mongo

    def pick_with_plan(session, script, start, end, cursor):
        session.plan(script, tui_explain.Scope.ALL)
        return orig_pick(session, script, start, end, cursor)

    with monkeypatch.context() as m:
        m.setattr(tui_explain, "pick_mongo", pick_with_plan)
        detected["explain_leaves_blocked_entries"] = len(
            failing(lambda: scenario_explain_production(sub_ctx("a")))
        )

    # 2) EXPLAIN ejecuta lo que sea tal cual (escrituras incluidas)
    def explain_anything(session, script, start, end, cursor, *, analyze):
        return tui_explain.Pick(tui_explain.mongo_body(script))

    with monkeypatch.context() as m:
        m.setattr(tui_app, "mongo_explain", explain_anything)
        detected["explain_runs_writes"] = len(
            failing(lambda: scenario_explain_rejects_writes(sub_ctx("b")))
        )

    # 3) comparar esquemas ofrece Mongo (el árbol de motores no lo excluye)
    with monkeypatch.context() as m:
        m.setattr(tui_app, "is_mongo", lambda engine: False)
        detected["diff_offers_mongo"] = len(failing(lambda: scenario_diff(sub_ctx("c"))))

    # 4) la ejecución no espera la carga del catálogo: «Sesión ocupada»
    with monkeypatch.context() as m:
        m.setattr(tui_complete.SessionCatalog, "wait_idle", lambda self, timeout: True)
        detected["run_ignores_catalog_load"] = len(
            failing(lambda: scenario_complete(sub_ctx("d"), release_after=0.4))
        )

    # 5) el árbol pierde la primera colección
    orig_add = ConnectionTree.set_db_children

    def add_tables_dropping_one(self, node, tables, views, *, mongo=False):
        orig_add(self, node, tables[1:], views, mongo=mongo)

    with monkeypatch.context() as m:
        m.setattr(ConnectionTree, "set_db_children", add_tables_dropping_one)
        detected["tree_drops_a_collection"] = len(
            failing(lambda: scenario_tree_and_pages(sub_ctx("e")))
        )

    # 6) F8 no pagina
    with monkeypatch.context() as m:
        m.setattr(TdbApp, "action_next_page", lambda self: None)
        detected["f8_does_not_page"] = len(failing(lambda: scenario_tree_and_pages(sub_ctx("f"))))

    # 7) el guardia evalúa con una política abierta: nada bloquea ni pide confirmación
    import tdb_session._session as session_mod
    from tdb_contracts import Policy

    real_eval = session_mod.evaluate_script

    def open_policy(statements, env, policy):
        return real_eval(statements, env, Policy(name="open"))

    with monkeypatch.context() as m:
        m.setattr(session_mod, "evaluate_script", open_policy)
        detected["guard_allows_everything"] = len(failing(lambda: scenario_guard(sub_ctx("g"))))

    record.check(
        "tui_mongo_sabotage",
        {
            **detected,
            "sabotages_run": len(detected),
            "sabotages_detected": sum(v >= 1 for v in detected.values()),
        },
        {name: (">=", 1) for name in detected}
        | {"sabotages_run": (">=", 7), "sabotages_detected": (">=", 7)},
    )
