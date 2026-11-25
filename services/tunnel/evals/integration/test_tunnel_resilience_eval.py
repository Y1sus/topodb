# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de resiliencia: el bastión cae, el túnel lo detecta, emite eventos y reconecta con backoff.
import threading
import time

import pytest

pytestmark = pytest.mark.eval

DETECT_MAX_S = 10.0
RECONNECT_MAX_S = 45.0


@pytest.mark.timeout(120)
def test_bastion_down_detected_and_reconnected(
    make_conn, open_tunnel, bastion, sql, waiter, record
):
    from tdb_tunnel import Supervisor, backoff

    tunnel, events = open_tunnel(make_conn("mysql"))
    assert sql.select1("mysql", *tunnel.endpoint) == 1

    t_kill = time.monotonic()
    bastion.kill()
    waiter(lambda: not tunnel.is_alive(), DETECT_MAX_S, 0.05, "detección de caída")
    detect_s = time.monotonic() - t_kill
    assert "down" in [e.kind.value for e in events]

    sup = Supervisor(
        tunnel,
        max_attempts=12,
        delays=lambda: backoff(base=0.3, factor=2.0, cap=2.0, jitter=0.1),
        on_event=events.append,
    )
    result: dict = {}

    def reconnect() -> None:
        try:
            result["endpoint"] = sup.ensure_alive()
        except Exception as exc:  # noqa: BLE001
            result["error"] = exc

    t_reconnect = time.monotonic()
    worker = threading.Thread(target=reconnect, daemon=True)
    worker.start()
    waiter(lambda: sum(e.kind.value == "retrying" for e in events) >= 2, 20, 0.05, "2 reintentos")
    bastion.start()
    worker.join(RECONNECT_MAX_S)
    reconnect_s = time.monotonic() - t_reconnect

    assert "error" not in result, result.get("error")
    retries = [e for e in events if e.kind.value == "retrying"]
    delays = [e.delay for e in retries]
    host, port = result["endpoint"]
    one = sql.select1("mysql", host, port)
    kinds = [e.kind.value for e in events]
    record.check(
        "tunnel_reconnect_after_bastion_kill",
        {
            "detect_seconds": round(detect_s, 2),
            "reconnect_seconds": round(reconnect_s, 2),
            "retry_events": len(retries),
            "backoff_grows": int(delays[1] > delays[0]),
            "reopened": int(kinds[-1] == "opened"),
            "select1_after": one,
        },
        {
            "detect_seconds": ("<", DETECT_MAX_S),
            "reconnect_seconds": ("<", RECONNECT_MAX_S),
            "retry_events": (">=", 2),
            "backoff_grows": ("==", 1),
            "reopened": ("==", 1),
            "select1_after": ("==", 1),
        },
    )
