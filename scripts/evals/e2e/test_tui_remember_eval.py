# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de «Recordar en el llavero» con la tui real, la sesión real y los 3 motores reales.
from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("tdb_tui")

import keyring.core  # noqa: E402
from keyring import set_keyring  # noqa: E402
from tdb_contracts import SecretRef  # noqa: E402
from tdb_secrets import SecretStore  # noqa: E402
from textual.widgets import Checkbox  # noqa: E402
from tui_exit_helpers import (  # noqa: E402
    CLEAN,
    ENGINES,
    Card,
    MemoryKeyring,
    TripwireKeyring,
    conn_id,
    tui,
    write_config,
)

pytestmark = pytest.mark.eval

WRONG = "wrong_pw_remember_7c1e"
SAVED = "Contraseña guardada en el llavero"


@pytest.fixture(scope="module", autouse=True)
def _keyring_tripwire():
    old = keyring.core._keyring_backend
    TripwireKeyring.calls = 0
    set_keyring(TripwireKeyring())
    yield
    keyring.core._keyring_backend = old


@pytest.fixture
def ctx(tmp_path, eval_env, sql, caplog):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    write_config(cfg, eval_env, sql.database)
    return {"cfg": cfg, "env": eval_env, "sql": sql, "tmp": tmp_path, "caplog": caplog}


def open_tui(ctx, engine, store):
    return tui(
        ctx["cfg"],
        ctx["env"],
        ctx["sql"].password,
        ctx["caplog"],
        ctx["tmp"],
        engine=engine,
        prompt=True,
        store=store,
        default_store=True,
    )


async def connect_with_prompt(t, cid: str, password: str, *, remember: bool, expect_ready=True):
    await t.select_conn_in_tree(cid)
    since = t.mark()
    await t.press("enter")
    await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal de contraseña")
    await t.type(password)
    if remember:
        await t.pilot.click("#remember")
        assert t.app.screen.query_one("#remember", Checkbox).value, "la casilla no quedó marcada"
        await t.pilot.click("#ok")  # con el foco en la casilla, Enter la alternaría
    else:
        await t.press("enter")
    if expect_ready:
        await t.until(lambda: cid in t.app.sessions, 60, "sesión")
        await t.until(lambda: "| ready" in t.status(), 30, "READY")
    return since


def merge_prefixed(card: Card, prefix: str, audit: dict) -> None:
    for key, value in audit.items():
        op, limit = CLEAN[key]
        card.num(f"{prefix}{key}", value, op, limit)


async def scenario_remember(ctx, engine) -> Card:
    card = Card()
    cid = conn_id(engine, "local")
    ref = SecretRef(f"tdb/tui-{cid}")
    password = ctx["sql"].password
    store = SecretStore(MemoryKeyring())

    # 1) Contraseña correcta con la casilla marcada: se guarda tras conectar bien.
    async with open_tui(ctx, engine, store) as t:
        since = await connect_with_prompt(t, cid, password, remember=True)
        await t.notice(SAVED, since)
        card.ok(
            "saved_notice_after_ready", any(SAVED in m for m in t.notices(since, "information"))
        )
        stored = store.get(ref)
        card.ok(
            "password_stored_under_secret_ref", stored is not None and stored.reveal() == password
        )
        card.num("prompts_first_connect", len(t.prompts), "==", 1)
        card.merge_audit(t.audit())
        await t.quit()

    # 2) Reabrir: ya no pregunta (sale del llavero) y conecta.
    async with open_tui(ctx, engine, store) as t:
        await t.select_conn_in_tree(cid)
        await t.press("enter")
        await t.until(lambda: cid in t.app.sessions, 60, "sesión sin prompt")
        await t.until(lambda: "| ready" in t.status(), 30, "READY sin prompt")
        card.num("prompts_after_remember", len(t.prompts), "==", 0)
        card.ok("reopen_ready", t.app.sessions[cid].state.value == "ready")
        merge_prefixed(card, "reopen_", t.audit())
        await t.quit()

    # 3) Casilla sin marcar: conecta pero no guarda; reabrir vuelve a preguntar.
    store2 = SecretStore(MemoryKeyring())
    async with open_tui(ctx, engine, store2) as t:
        since = await connect_with_prompt(t, cid, password, remember=False)
        await asyncio.sleep(1.0)
        card.ok("unticked_nothing_stored", store2.get(ref) is None)
        card.ok("unticked_no_saved_notice", not any(SAVED in m for m in t.notices(since)))
        await t.quit()
    async with open_tui(ctx, engine, store2) as t:
        await t.select_conn_in_tree(cid)
        await t.press("enter")
        await t.until(lambda: t.screen_name() == "PasswordModal", 20, "modal otra vez")
        card.num("prompts_when_not_remembered", len(t.prompts), "==", 1)
        await t.press("escape")
        await t.until(lambda: cid not in t.app.connecting, 20, "fin del intento")
        await t.quit()

    # 4) Contraseña incorrecta con la casilla marcada: falla y NO se guarda.
    store3 = SecretStore(MemoryKeyring())
    async with open_tui(ctx, engine, store3) as t:
        t.extra_secrets.append(WRONG)
        since = await connect_with_prompt(t, cid, WRONG, remember=True, expect_ready=False)
        await t.notice("No se pudo conectar", since, 60)
        await t.until(lambda: cid not in t.app.connecting, 30, "fin del intento")
        card.ok("wrong_password_not_stored", store3.get(ref) is None)
        card.ok("wrong_password_no_saved_notice", not any(SAVED in m for m in t.notices(since)))
        card.ok("wrong_password_no_session", cid not in t.app.sessions)
        merge_prefixed(card, "wrong_", t.audit(allowed_errors=("No se pudo conectar",)))
        await t.quit()

    card.num("real_keyring_calls", TripwireKeyring.calls, "==", 0)
    return card


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(240)
def test_tui_remember_password_end_to_end(engine, ctx, record):
    card = asyncio.run(scenario_remember(ctx, engine))
    record.check(f"tui_remember_{engine}", card.metrics, card.thresholds)
