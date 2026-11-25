# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de cancelación: la consulta larga se mata en el servidor y la conexión se reutiliza.
import threading
import time
import uuid

import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402
from tdb_driver import QueryCancelled  # noqa: E402

pytestmark = pytest.mark.eval

CANCEL_AFTER_S = 2.0
TOTAL_MAX_S = 5.0
GONE_MAX_S = 3.0
SLEEP = {"mysql": "SLEEP(30)", "mariadb": "SLEEP(30)", "postgresql": "pg_sleep(30)"}


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
@pytest.mark.timeout(60)
def test_cancel_kills_server_query(engine, driver_factory, sql, waiter, record):
    env = driver_factory(engine)
    d, endpoint = env.driver, env.endpoint
    marker = f"tdb-eval-{uuid.uuid4().hex[:10]}"
    text = f"SELECT {SLEEP[engine]} /* {marker} */"
    out: dict = {}

    def worker() -> None:
        t0 = time.monotonic()
        try:
            cur = d.execute(Statement(text))
            cur.fetch(10)
            out["outcome"] = "completed"
        except Exception as exc:  # noqa: BLE001
            out["outcome"] = type(exc).__name__
            out["exc"] = exc
        out["ended"] = time.monotonic()
        out["start"] = t0

    th = threading.Thread(target=worker)
    th.start()
    waiter(lambda: sql.query_visible(engine, *endpoint, marker), 10, 0.1, "query en el servidor")
    visible = 1
    time.sleep(max(0.0, CANCEL_AFTER_S - (time.monotonic() - out.get("start", time.monotonic()))))
    t_cancel = time.monotonic()
    d.cancel()
    th.join(TOTAL_MAX_S + 5)
    assert not th.is_alive(), "el hilo no terminó tras cancel()"
    total = out["ended"] - out["start"]
    after_cancel = out["ended"] - t_cancel
    gone = 0
    try:
        waiter(
            lambda: not sql.query_visible(engine, *endpoint, marker),
            GONE_MAX_S,
            0.1,
            "query ausente",
        )
        gone = 1
    except TimeoutError:
        pass
    reuse = d.execute(Statement("SELECT 1 AS one")).fetch(1).rows
    record.check(
        f"driver_cancel_{engine}",
        {
            "outcome_cancelled": int(out["outcome"] == "QueryCancelled"),
            "total_seconds": round(total, 2),
            "seconds_after_cancel": round(after_cancel, 2),
            "visible_before_cancel": visible,
            "gone_from_server": gone,
            "connection_reusable": int(reuse == ((1,),)),
        },
        {
            "outcome_cancelled": ("==", 1),
            "total_seconds": ("<", TOTAL_MAX_S),
            "seconds_after_cancel": ("<", 3.0),
            "visible_before_cancel": ("==", 1),
            "gone_from_server": ("==", 1),
            "connection_reusable": ("==", 1),
        },
    )
    assert isinstance(out["exc"], QueryCancelled)


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
@pytest.mark.timeout(60)
def test_stale_cancel_does_not_poison_next_execute(engine, driver_factory, record):
    d = driver_factory(engine).driver
    outcomes = []
    for _ in range(3):
        d.cancel()
        try:
            cur = d.execute(Statement("SELECT 1 AS one"))
            outcomes.append(cur.fetch(1).rows == ((1,),))
            cur.close()
        except QueryCancelled:
            outcomes.append(False)
        d.cancel()
    record.check(
        f"driver_cancel_stale_{engine}",
        {"executes": len(outcomes), "ok": sum(outcomes)},
        {"executes": ("==", 3), "ok": ("==", 3)},
    )
