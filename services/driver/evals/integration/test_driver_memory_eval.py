# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de memoria: SELECT de 5 millones de filas paginado con crecimiento de RSS acotado.
# ruff: noqa: S608
import gc
import os
import threading
import time

import pytest

pytest.importorskip("tdb_driver")
from tdb_contracts import Statement  # noqa: E402

pytestmark = pytest.mark.eval

ROWS = 5_000_000
PAGE = 10_000
RSS_GROWTH_MAX_MB = 150.0
PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")

PRELUDE = {
    "mysql": "SET SESSION cte_max_recursion_depth = 6000000",
    "mariadb": "SET SESSION max_recursive_iterations = 6000000",
}
QUERY = {
    "mysql": (
        f"WITH RECURSIVE seq(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < {ROWS}) "
        "SELECT n, n * 2 AS doble FROM seq"
    ),
    "postgresql": f"SELECT g AS n, g * 2 AS doble FROM generate_series(1, {ROWS}) AS g",
}
QUERY["mariadb"] = QUERY["mysql"]


def rss_mb() -> float:
    with open("/proc/self/statm", encoding="ascii") as fh:
        return int(fh.read().split()[1]) * PAGE_SIZE / 1024 / 1024


class RssSampler:
    def __init__(self) -> None:
        self.peak = rss_mb()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            self.peak = max(self.peak, rss_mb())

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._thread.join()
        self.peak = max(self.peak, rss_mb())


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
@pytest.mark.timeout(600)
def test_five_million_rows_bounded_memory(engine, driver_factory, record):
    d = driver_factory(engine).driver
    if engine in PRELUDE:
        d.execute(Statement(PRELUDE[engine]))
    gc.collect()
    baseline = rss_mb()
    count = total = pages = 0
    t0 = time.monotonic()
    with RssSampler() as sampler:
        cur = d.execute(Statement(QUERY[engine]), fetch_size=PAGE)
        while True:
            page = cur.fetch(PAGE)
            count += len(page.rows)
            total += sum(r[0] for r in page.rows)
            pages += 1
            if not page.has_more:
                break
        cur.close()
    elapsed = time.monotonic() - t0
    record.check(
        f"driver_memory_{engine}",
        {
            "rows": count,
            "sum_ok": int(total == ROWS * (ROWS + 1) // 2),
            "pages": pages,
            "rss_growth_mb": round(sampler.peak - baseline, 1),
            "baseline_mb": round(baseline, 1),
            "seconds": round(elapsed, 1),
            "rows_per_second": round(count / elapsed),
        },
        {
            "rows": ("==", ROWS),
            "sum_ok": ("==", 1),
            "rss_growth_mb": ("<", RSS_GROWTH_MAX_MB),
        },
    )
