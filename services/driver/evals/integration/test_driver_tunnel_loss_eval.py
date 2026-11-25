# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de caída del túnel en consulta larga: ConnectionLost claro y recuperación.
import threading
import time
import uuid

import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402
from tdb_driver import ConnectionLost  # noqa: E402

pytestmark = pytest.mark.eval

LOST_MAX_S = 15.0
SLEEP = {"mysql": "SLEEP(30)", "postgresql": "pg_sleep(30)"}


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.timeout(120)
def test_tunnel_drop_during_long_query(
    engine, driver_factory, bastion, sql, waiter, record, eval_env
):
    from tdb_driver import open_driver
    from tdb_tunnel import Supervisor, backoff

    env = driver_factory(engine)
    marker = f"tdb-eval-{uuid.uuid4().hex[:10]}"
    out: dict = {}

    def worker() -> None:
        try:
            env.driver.execute(Statement(f"SELECT {SLEEP[engine]} /* {marker} */")).fetch(10)
            out["outcome"] = "completed"
        except Exception as exc:  # noqa: BLE001
            out["outcome"] = type(exc).__name__
            out["exc"] = exc
        out["ended"] = time.monotonic()

    th = threading.Thread(target=worker)
    th.start()
    waiter(
        lambda: sql.query_visible(engine, *env.endpoint, marker), 10, 0.1, "query en el servidor"
    )
    t_kill = time.monotonic()
    bastion.kill()
    th.join(LOST_MAX_S + 5)
    assert not th.is_alive()
    lost_s = out["ended"] - t_kill
    message = str(out.get("exc", ""))

    follow_up = "ninguno"
    try:
        env.driver.execute(Statement("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        follow_up = type(exc).__name__

    sup = Supervisor(
        env.tunnel,
        max_attempts=12,
        delays=lambda: backoff(base=0.3, factor=2.0, cap=2.0, jitter=0.1),
    )
    threading.Timer(1.0, bastion.start).start()
    endpoint = sup.ensure_alive()
    fresh = open_driver(env.conn, sql.password, endpoint)
    try:
        one = fresh.execute(Statement("SELECT 1 AS one")).fetch(1).rows
    finally:
        fresh.close()
    record.check(
        f"driver_tunnel_loss_{engine}",
        {
            "outcome_connection_lost": int(out["outcome"] == "ConnectionLost"),
            "seconds_to_error": round(lost_s, 2),
            "message_clear": int(bool(message) and sql.password not in message),
            "driver_stays_lost": int(follow_up == "ConnectionLost"),
            "recovered_select1": int(one == ((1,),)),
        },
        {
            "outcome_connection_lost": ("==", 1),
            "seconds_to_error": ("<", LOST_MAX_S),
            "message_clear": ("==", 1),
            "driver_stays_lost": ("==", 1),
            "recovered_select1": ("==", 1),
        },
    )
    assert isinstance(out["exc"], ConnectionLost)
