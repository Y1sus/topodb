# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals MySQL/MariaDB: cerrar sin leer no abre conexión (cuenta Com_kill); enorme: 1 KILL máx.
# ruff: noqa: S608
import os
import statistics
import time

import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb"]
STATEMENTS = int(os.environ.get("TDB_EVAL_UNREAD_STATEMENTS", 200))
LATENCY_MS = 50
MAX_TRIPS = 1.5
ROWS = 3_000_000
PRELUDE = {
    "mysql": f"SET SESSION cte_max_recursion_depth = {ROWS + 1000}",
    "mariadb": f"SET SESSION max_recursive_iterations = {ROWS + 1000}",
}
BIG = (
    f"WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < {ROWS}) "
    "SELECT n, n * 2 AS doble FROM seq"
)


def _kills(monitor) -> int:
    cur = monitor.execute(Statement("SHOW GLOBAL STATUS LIKE 'Com_kill'"))
    value = int(cur.fetch(10).rows[0][1])
    cur.close()
    return value


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(900)
def test_unread_small_results_send_no_kill(engine, driver_factory, toxi, record):
    d = driver_factory(engine, toxiproxy=True).driver
    monitor = driver_factory(engine).driver
    toxi.add_latency(engine, LATENCY_MS, "downstream")
    before = _kills(monitor)
    times: list[float] = []
    errors = 0
    for i in range(STATEMENTS):
        t = time.perf_counter()
        try:
            d.execute(Statement(f"SELECT {i} AS n, 'fila-{i}' AS s")).close()
        except Exception:  # noqa: BLE001
            errors += 1
        times.append((time.perf_counter() - t) * 1000)
    after = _kills(monitor)
    toxi.reset()
    alive = d.execute(Statement("SELECT 1")).fetch(10).rows[0][0]
    p50 = statistics.median(times)
    record.check(
        f"driver_unread_small_{engine}",
        {
            "statements": STATEMENTS,
            "errors": errors,
            "kills": after - before,
            "statement_p50_ms": round(p50, 1),
            "p50_trips": round(p50 / LATENCY_MS, 2),
            "alive": int(alive == 1),
        },
        {
            "errors": ("==", 0),
            "kills": ("==", 0),
            "p50_trips": ("<=", MAX_TRIPS),
            "alive": ("==", 1),
        },
    )


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.timeout(300)
def test_unread_huge_result_kills_at_most_once_and_stays_usable(engine, driver_factory, record):
    d = driver_factory(engine).driver
    monitor = driver_factory(engine).driver
    d.execute(Statement(PRELUDE[engine]))
    before = _kills(monitor)
    t0 = time.monotonic()
    d.execute(Statement(BIG), fetch_size=1000).close()
    closed_in = time.monotonic() - t0
    kills = _kills(monitor) - before
    alive = d.execute(Statement("SELECT 7")).fetch(10).rows[0][0]
    record.check(
        f"driver_unread_huge_{engine}",
        {
            "rows_in_result": ROWS,
            "kills": kills,
            "close_seconds": round(closed_in, 2),
            "alive": int(alive == 7),
        },
        {
            "kills": ("<=", 1),
            "close_seconds": ("<=", 30),
            "alive": ("==", 1),
        },
    )
