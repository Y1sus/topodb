# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval principal: script largo con latencia inyectada, con reporte y sin congelar la UI.
import os
import statistics
import threading
import time

import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402

pytestmark = pytest.mark.eval

QUICK = os.environ.get("TDB_EVAL_SCRIPT_STATEMENTS")
# PostgreSQL: BEGIN+DECLARE+FETCH en un pipeline y COMMIT en el mismo cierre: 2 viajes por SELECT.
STATEMENTS = {
    "mysql": int(QUICK or 5000),
    "postgresql": int(QUICK or 5000),
}
LATENCY_MS = 50
MAX_TRIPS = {"mysql": 1.5, "postgresql": 2.5}
HEARTBEAT_S = 0.1
HEARTBEAT_LAG_MAX_MS = 250.0
TOXI = {"mysql": "mysql", "postgresql": "postgres"}


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
@pytest.mark.timeout(1500)
def test_long_script_with_latency_does_not_block(engine, driver_factory, toxi, record):
    env = driver_factory(engine, toxiproxy=True)
    d = env.driver
    count = STATEMENTS[engine]
    toxi.add_latency(TOXI[engine], LATENCY_MS, "downstream")
    report: list[tuple[int, float, int]] = []
    errors: list[str] = []

    def script() -> None:
        for i in range(count):
            t = time.perf_counter()
            try:
                cur = d.execute(Statement(f"SELECT {i} AS n, 'fila-{i}' AS s"))
                rows = cur.fetch(100).rows
                cur.close()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{i}: {type(exc).__name__}")
                return
            if rows != ((i, f"fila-{i}"),):
                errors.append(f"{i}: resultado inesperado {rows!r}")
            report.append((i, (time.perf_counter() - t) * 1000, len(rows)))

    worker = threading.Thread(target=script, name="script")
    t0 = time.monotonic()
    worker.start()
    max_lag = 0.0
    beats = 0
    while worker.is_alive():
        before = time.perf_counter()
        time.sleep(HEARTBEAT_S)
        max_lag = max(max_lag, (time.perf_counter() - before - HEARTBEAT_S) * 1000)
        beats += 1
    worker.join()
    elapsed = time.monotonic() - t0
    ms = sorted(r[1] for r in report)
    record.check(
        f"driver_script_{engine}",
        {
            "statements": len(report),
            "errors": len(errors),
            "report_rows_ok": int(all(r[2] == 1 for r in report)),
            "heartbeat_max_lag_ms": round(max_lag, 1),
            "heartbeats": beats,
            "latency_injected_ms": LATENCY_MS,
            "statement_p50_ms": round(statistics.median(ms), 1) if ms else 0,
            "statement_p95_ms": round(ms[int(len(ms) * 0.95) - 1], 1) if ms else 0,
            "statement_max_ms": round(ms[-1], 1) if ms else 0,
            "p50_trips": round(statistics.median(ms) / LATENCY_MS, 2) if ms else 0,
            "projection_5000_seconds": round(elapsed / max(len(report), 1) * 5000, 1),
            "total_seconds": round(elapsed, 1),
        },
        {
            "statements": ("==", count),
            "errors": ("==", 0),
            "report_rows_ok": ("==", 1),
            "heartbeat_max_lag_ms": ("<", HEARTBEAT_LAG_MAX_MS),
            "statement_p50_ms": (">=", LATENCY_MS * 0.9),
            "p50_trips": ("<=", MAX_TRIPS[engine]),
        },
    )
