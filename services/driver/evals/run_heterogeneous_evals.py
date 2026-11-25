# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de MongoDB heterogéneo: driver + export no pierden claves ni valores (ida y vuelta).
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))
sys.path.insert(0, str(HERE.parents[1] / "export" / "src"))
sys.path.insert(0, str(HERE.parent / "tests"))

from driver_fakes import PASSWORD, make_conn  # noqa: E402
from driver_mongo_fakes import FakeMongoServer  # noqa: E402
from tdb_contracts import Statement  # noqa: E402
from tdb_driver import open_driver  # noqa: E402
from tdb_driver.mongo_rows import cell  # noqa: E402
from tdb_export import ExportError, export_pages  # noqa: E402

THRESHOLD = 1.0
SEED = 20260602
CASES = 300
KEYS = ["a", "b", "c", "nombre", "tags", "meta", "n", "ok", "x.y", "ñ"]


def _value(rng: random.Random) -> Any:
    return rng.choice(
        [
            rng.randrange(-5, 1000),
            f"t{rng.randrange(100)}",
            True,
            rng.random() * 100,
            None,
            {"k": rng.randrange(9), "z": [1, "u"]},
            [rng.randrange(5), None],
            "",
        ]
    )


def make_docs(rng: random.Random) -> list[dict[str, Any]]:
    docs = []
    for i in range(rng.choice([0, 1, 2, 7, 25, 60])):
        doc: dict[str, Any] = {"_id": i}
        for key in rng.sample(KEYS, rng.randrange(0, 6)):
            doc[key] = _value(rng)
        docs.append(doc)
    return docs


def pages_of(docs: list[dict[str, Any]], fetch_size: int):
    srv = FakeMongoServer()
    srv.docs[("app", "u")] = docs
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, ("127.0.0.1", 40001), database="app",
        connect_factory=srv.connect,
    )  # fmt: skip
    cur = drv.execute(Statement("db.u.find()"), fetch_size=fetch_size)
    try:
        while True:
            page = cur.fetch()
            yield page
            if not page.has_more:
                return
    finally:
        cur.close()


def _expected(doc: dict[str, Any]) -> dict[str, Any]:
    return {k: cell(v) for k, v in doc.items() if cell(v) is not None}


def _same(doc: dict[str, Any], got: dict[str, Any]) -> bool:
    return _expected(doc) == {k: v for k, v in got.items() if v is not None}


def _read(fmt: str, path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    if fmt == "json":
        return json.loads(text)
    return [json.loads(x) for x in text.splitlines()]


def _case(i: int, rng: random.Random) -> dict[str, bool]:
    docs = make_docs(rng)
    fetch = rng.choice([1, 2, 3, 5, 10, 1000])
    out: dict[str, bool] = {}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for fmt in ("ndjson", "json"):
            tag = f"caso{i}:{fmt}"
            dest = base / f"o.{fmt}"
            try:
                rep = export_pages(pages_of(docs, fetch), dest, fmt)
                got = _read(fmt, dest)
                out[f"{tag}:filas"] = rep.rows == len(docs) == len(got)
                out[f"{tag}:valores"] = all(_same(d, g) for d, g in zip(docs, got, strict=False))
                keys = {k for d in docs for k, v in d.items() if cell(v) is not None}
                out[f"{tag}:claves"] = keys <= {k for g in got for k in g}
            except Exception:
                out[f"{tag}:filas"] = out[f"{tag}:valores"] = out[f"{tag}:claves"] = False
        tag = f"caso{i}:csv"
        dest = base / "o.csv"
        try:
            export_pages(pages_of(docs, fetch), dest, "csv")
            import csv

            with dest.open(encoding="utf-8", newline="") as fh:
                table = list(csv.reader(fh))
            header, body = (table[0] if table else []), table[1:]
            keys = {k for d in docs for k in d}
            ok = keys <= set(header) and len(body) == len(docs)
            for d, r in zip(docs, body, strict=False):
                row = dict(zip(header, r, strict=True))
                ok = ok and all(_csv(cell(v)) == row.get(k, "") for k, v in d.items())
            out[f"{tag}:completo_o_falla"] = ok
        except ExportError as exc:
            out[f"{tag}:completo_o_falla"] = (
                "columnas nuevas" in str(exc) and sorted(p.name for p in base.iterdir()) == [
                    "o.json",
                    "o.ndjson",
                ]
            )  # fmt: skip
        except Exception:
            out[f"{tag}:completo_o_falla"] = False
    return out


def _csv(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, float) else str(value)


def run(cases: int = CASES) -> dict[str, Any]:
    rng = random.Random(SEED)
    checks: dict[str, bool] = {}
    for i in range(cases):
        checks.update(_case(i, rng))
    failed = [k for k, v in checks.items() if not v]
    return {
        "total": len(checks),
        "passed": len(checks) - len(failed),
        "rate": (len(checks) - len(failed)) / len(checks),
        "threshold": THRESHOLD,
        "failed": failed,
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({**report, "ts": datetime.now(UTC).isoformat(), "eval": "heterogeneas"})
            + "\n"
        )
    print(f"driver heterogéneas: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())
