# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de export: tablas aleatorias hostiles, relectura independiente y errores inyectados.
# ruff: noqa: S311
from __future__ import annotations

import base64
import csv
import io
import json
import random
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SRC = HERE.parent / "src"
CONTRACTS = HERE.parents[2] / "contracts" / "src"
for _p in (SRC, CONTRACTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tdb_contracts import ArrayText, Column, JsonText, QueryResult  # noqa: E402
from tdb_export import (  # noqa: E402
    COPY_FORMATS,
    ExportCancelled,
    ExportError,
    ExportExists,
    export_pages,
    render_selection,
)

THRESHOLD = 1.0
SEED = 20260607
CASES = 300
PERF_ROWS = 2_000_000
PERF_LIMIT_MB = 50
FORMATS = ("csv", "json", "ndjson")

TEXTS = [
    "",
    " ",
    "hola",
    "a,b",
    'con "comillas"',
    '"',
    '""',
    "línea1\nlínea2",
    "crlf\r\nfin",
    "solo\rcr",
    "tab\tinterno",
    "ñandú ✓ 日本語 🚀 مرحبا",
    "\x00nul",
    "=1+1",
    "+cmd",
    "-2",
    "@SUM(A1)",
    "\tinicio",
    "'ya",
    "NULL",
    "null",
    "true",
    "1e5",
    "[1,2]",
    '{"a":1}',
    "x" * 3000,
    ",,,",
    "\n",
    "\r\n",
    '",\n"',
]
NAMES = ["id", "name", "a", "a", "Ñ", "col con espacio", 'q"q', "x,y", "n\nl", "", "=cmd()", "b_2"]


class Odd:
    def __init__(self, n: int) -> None:
        self.n = n

    def __str__(self) -> str:
        return f"ODD<{self.n}>"


def _guarded(s: str, guard: bool) -> str:
    return "'" + s if guard and s and s[0] in "=+-@\t\r" else s


def gen_value(rng: random.Random, guard: bool) -> tuple[Any, str, Any]:
    """Devuelve (valor, celda csv esperada, valor json esperado) construidos a mano."""
    k = rng.randrange(17)
    if k == 0:
        return None, "", None
    if k == 1:
        b = rng.random() < 0.5
        return b, "true" if b else "false", b
    if k == 2:
        n = rng.choice([0, 1, -1, 42, -(10**9), 10**30, rng.randrange(-(10**6), 10**6)])
        return n, str(n), n
    if k == 3:
        f = rng.choice([0.5, -0.0, 1e300, 1e-300, 0.1, rng.uniform(-1e6, 1e6)])
        return f, repr(f), f
    if k == 4:
        f, word = rng.choice(
            [(float("nan"), "nan"), (float("inf"), "inf"), (-float("inf"), "-inf")]
        )
        return f, word, None
    if k in (5, 6, 7):
        s = rng.choice(TEXTS) if k != 7 else "".join(rng.choice(TEXTS[:20]) for _ in range(3))
        return s, _guarded(s, guard), s
    if k == 8:
        d = Decimal(rng.choice(["0", "10.250", "-0.5", "1E+3", "123456789.123456789", "-5"]))
        return d, str(d), str(d)
    if k == 9:
        dt = datetime(
            2000 + rng.randrange(40),
            1 + rng.randrange(12),
            1 + rng.randrange(28),
            rng.randrange(24),
            rng.randrange(60),
            rng.randrange(60),
            rng.randrange(1_000_000),
            tzinfo=UTC if rng.random() < 0.5 else None,
        )
        return dt, dt.isoformat(), dt.isoformat()
    if k == 10:
        d = date(1990 + rng.randrange(60), 1 + rng.randrange(12), 1 + rng.randrange(28))
        return d, d.isoformat(), d.isoformat()
    if k == 11:
        t = time(rng.randrange(24), rng.randrange(60), rng.randrange(60))
        return t, t.isoformat(), t.isoformat()
    if k == 12:
        b = bytes(rng.randrange(256) for _ in range(rng.randrange(8)))
        return b, "0x" + b.hex(), "base64:" + base64.b64encode(b).decode()
    if k == 13:
        u = uuid.UUID(int=rng.getrandbits(128))
        return u, str(u), str(u)
    if k == 14:
        h, m, s = rng.randrange(100), rng.randrange(60), rng.randrange(60)
        td = timedelta(hours=h, minutes=m, seconds=s)
        return td, f"{h}:{m:02d}:{s:02d}", f"{h}:{m:02d}:{s:02d}"
    if k == 15:
        o = Odd(rng.randrange(1000))
        return o, str(o), str(o)
    nested = {"k": [rng.randrange(10), rng.choice(TEXTS[:12]), None], "z": {"n": True}}
    return nested, json.dumps(nested, ensure_ascii=False, separators=(",", ":")), nested


class Case:
    def __init__(self, rng: random.Random) -> None:
        self.guard = rng.random() < 0.3
        self.names = [rng.choice(NAMES) for _ in range(rng.randrange(1, 7))]
        self.pages: list[QueryResult] = []
        self.csv_rows: list[list[str]] = []
        self.json_rows: list[list[Any]] = []
        cols = tuple(Column(n, "x") for n in self.names)
        for _ in range(rng.choice([0, 1, 1, 2, 3, 5])):
            size = rng.choice([0, 1, 2, 7, 30, 30, 30])
            if rng.random() < 0.02:
                size = rng.choice([1000, 1001, 2100])
            rows = []
            for _ in range(size):
                vals = [gen_value(rng, self.guard) for _ in self.names]
                rows.append(tuple(v[0] for v in vals))
                self.csv_rows.append([v[1] for v in vals])
                self.json_rows.append([v[2] for v in vals])
            self.pages.append(QueryResult(cols, tuple(rows)))
        used: set[str] = set()
        self.keys = []
        for n in self.names:
            cand, i = n, 2
            while cand in used:
                cand = f"{n}_{i}"
                i += 1
            used.add(cand)
            self.keys.append(cand)

    def iter_pages(self):
        yield from self.pages


def parse_csv(data: bytes) -> list[list[str]]:
    """Parser RFC 4180 mínimo, independiente del módulo csv."""
    text = data.decode("utf-8")
    rows: list[list[str]] = []
    row: list[str] = []
    cell: list[str] = []
    i, n, quoted = 0, len(text), False
    while i < n:
        c = text[i]
        if quoted:
            if c == '"':
                if i + 1 < n and text[i + 1] == '"':
                    cell.append('"')
                    i += 1
                else:
                    quoted = False
            else:
                cell.append(c)
        elif c == '"' and not cell:
            quoted = True
        elif c == ",":
            row.append("".join(cell))
            cell = []
        elif c == "\r" and text[i + 1 : i + 2] == "\n":
            row.append("".join(cell))
            rows.append(row)
            row, cell = [], []
            i += 1
        else:
            cell.append(c)
        i += 1
    if quoted or cell or row:
        raise ValueError("csv sin terminar")
    return rows


def _no_const(name: str) -> Any:
    raise ValueError(name)


def expected_csv(case: Case) -> list[list[str]]:
    if not case.pages:
        return []
    return [[_guarded(n, case.guard) for n in case.names], *case.csv_rows]


def expected_json(case: Case) -> list[dict[str, Any]]:
    return [dict(zip(case.keys, r, strict=True)) for r in case.json_rows]


def read_back(case: Case, fmt: str, path: Path) -> bool:
    data = path.read_bytes()
    if fmt == "csv":
        return parse_csv(data) == expected_csv(case)
    text = data.decode("utf-8")
    if fmt == "json":
        return json.loads(text, parse_constant=_no_const) == expected_json(case) and text.endswith(
            "\n"
        )
    lines = text.split("\n")
    return lines[-1] == "" and [
        json.loads(x, parse_constant=_no_const) for x in lines[:-1]
    ] == expected_json(case)


class Boom(Exception):
    pass


def _fails_at(case: Case, at: int):
    for i, p in enumerate(case.pages):
        if i == at:
            raise Boom
        yield p
    raise Boom


def _case_checks(i: int, rng: random.Random) -> dict[str, bool]:
    case = Case(rng)
    out: dict[str, bool] = {}
    total = sum(len(p.rows) for p in case.pages)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for fmt in FORMATS:
            d = base / fmt
            d.mkdir()
            dest = d / f"salida.{fmt}"
            tag = f"caso{i}:{fmt}"
            try:
                rep = export_pages(case.iter_pages(), dest, fmt, formula_guard=case.guard)
                out[f"{tag}:relectura"] = read_back(case, fmt, dest)
                out[f"{tag}:reporte"] = rep.rows == total and rep.bytes == dest.stat().st_size
            except Exception:
                out[f"{tag}:relectura"] = out[f"{tag}:reporte"] = False
            out[f"{tag}:sin_temporal"] = sorted(p.name for p in d.iterdir()) == [dest.name]
            out[f"{tag}:permisos"] = (dest.stat().st_mode & 0o777) == 0o600

            e = base / f"err_{fmt}"
            e.mkdir()
            at = rng.randrange(len(case.pages) + 1)
            out[f"{tag}:error_sin_parcial"] = _error_leaves_nothing(case, e, fmt, at, rng)

        c = base / "cancel"
        c.mkdir()
        k = rng.randrange(0, 4)
        calls = []

        def cancel(k=k, calls=calls):
            calls.append(1)
            return len(calls) > k

        try:
            export_pages(
                case.iter_pages(), c / "x.csv", "csv", cancel=cancel, formula_guard=case.guard
            )
            raised = False
        except ExportCancelled:
            raised = True
        names = sorted(p.name for p in c.iterdir())
        out[f"caso{i}:cancelacion"] = (
            names == [] if raised else names == ["x.csv"] and read_back(case, "csv", c / "x.csv")
        )
    return out


def _error_leaves_nothing(case: Case, d: Path, fmt: str, at: int, rng: random.Random) -> bool:
    dest = d / f"x.{fmt}"
    overwrite = rng.random() < 0.5
    if overwrite:
        dest.write_text("previo", encoding="utf-8")
    try:
        export_pages(_fails_at(case, at), dest, fmt, overwrite=overwrite)
    except Boom:
        pass
    else:
        return False
    names = sorted(p.name for p in d.iterdir())
    if overwrite:
        return names == [dest.name] and dest.read_text(encoding="utf-8") == "previo"
    return names == []


def _fixed_checks() -> dict[str, bool]:
    out: dict[str, bool] = {}
    pg = QueryResult((Column("a", "x"),), ((1,), (2,)))
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        real = base / "real"
        real.write_text("intacto")
        link = base / "link.csv"
        link.symlink_to(real)
        for ow in (False, True):
            try:
                export_pages([pg], link, "csv", overwrite=ow)
                out[f"fijo:symlink:{ow}"] = False
            except Exception:
                out[f"fijo:symlink:{ow}"] = real.read_text() == "intacto" and link.is_symlink()
        ex = base / "e.csv"
        ex.write_text("previo")
        try:
            export_pages([pg], ex, "csv")
            out["fijo:existe"] = False
        except ExportExists:
            out["fijo:existe"] = ex.read_text() == "previo"
        grown = [
            QueryResult((Column("a", "x"),), ((1,),)),
            QueryResult((Column("a", "x"), Column("b", "x")), ((2, 3),)),
        ]
        for fmt, want in (("ndjson", [{"a": 1}, {"a": 2, "b": 3}]), ("json", None)):
            dest = base / f"g.{fmt}"
            export_pages(iter(grown), dest, fmt)
            rows = (
                [json.loads(x) for x in dest.read_text().split("\n") if x]
                if want
                else (json.loads(dest.read_text()))
            )
            out[f"fijo:columnas_nuevas:{fmt}"] = rows == [{"a": 1}, {"a": 2, "b": 3}]
        csv_dir = base / "gc"
        csv_dir.mkdir()
        try:
            export_pages(iter(grown), csv_dir / "g.csv", "csv")
            out["fijo:columnas_nuevas:csv"] = False
        except ExportError as exc:
            out["fijo:columnas_nuevas:csv"] = "columnas nuevas" in str(exc) and not list(
                csv_dir.iterdir()
            )
        nested = base / "n1" / "n2" / "o.json"
        export_pages([pg], nested, "json")
        out["fijo:mkdir_0700"] = (base / "n1").stat().st_mode & 0o777 == 0o700 and (
            base / "n1" / "n2"
        ).stat().st_mode & 0o777 == 0o700
    return out


def _selection_checks() -> dict[str, bool]:
    rows = [(t, None) for t in TEXTS]
    out: dict[str, bool] = {}
    for fmt in COPY_FORMATS:
        text = render_selection(["a", "a"], rows, fmt, null_text="NULL")
        if fmt in ("csv", "tsv"):
            reader = csv.reader(
                io.StringIO(text, newline=""),
                delimiter="," if fmt == "csv" else "\t",
                strict=True,
            )
            ok = list(reader) == [["a", "a"], *([t, "NULL"] for t in TEXTS)]
        elif fmt == "markdown":
            lines = text.splitlines()
            ok = len(lines) == len(rows) + 2 and all(
                len(re.findall(r"\|", re.sub(r"\\.", "", x))) == 3 for x in lines
            )
        else:
            objs = json.loads(text) if fmt == "json" else [json.loads(x) for x in text.split("\n")]
            ok = objs == [{"a": t, "a_2": None} for t in TEXTS]
        out[f"fijo:portapapeles:{fmt}"] = ok and not text.endswith("\n")
    return out


JSON_STRINGS = [*TEXTS[:20], "a  b", "\\", '\\" ', "fin\\", "\u2028 \u2029", "\u00a0 \x85"]
JSON_SPACES = ["", "", " ", "\n", "\r\n", "\t", "  \n  "]
LONG_NUMBERS = ["12345678901234567890.123", "-0.10", "1e400", "9" * 40]


def _json_tokens(rng: random.Random, depth: int = 0) -> list[str]:
    k = rng.randrange(6 if depth < 4 else 4)
    if k == 0:
        return [rng.choice(["null", "true", "false"])]
    if k == 1:
        return [rng.choice(LONG_NUMBERS)]
    if k in (2, 3):
        return [json.dumps(rng.choice(JSON_STRINGS), ensure_ascii=rng.random() < 0.3)]
    tokens = ["[" if k == 4 else "{"]
    for i in range(rng.randrange(4)):
        if i:
            tokens.append(",")
        if k == 5:
            tokens += [json.dumps(f"{i} {rng.choice(JSON_STRINGS)}", ensure_ascii=False), ":"]
        tokens += _json_tokens(rng, depth + 1)
    tokens.append("]" if k == 4 else "}")
    return tokens


def _server_text_checks(cases: int = 200) -> dict[str, bool]:
    """json y arreglos como texto del servidor; el fragmento esperado se arma token a token."""
    rng = random.Random(SEED + 1)
    rows, lines, cells = [], [], []
    for i in range(cases):
        tokens = _json_tokens(rng)
        spaced = "".join(rng.choice(JSON_SPACES) + t for t in tokens) + rng.choice(JSON_SPACES)
        items = [rng.choice(["x", "a,b", 'q"q', None]) for _ in range(rng.randrange(4))]
        literal = "{" + ",".join("NULL" if x is None else json.dumps(x) for x in items) + "}"
        rows.append((i, JsonText(spaced), ArrayText(literal, lambda _, v=items: v)))
        array = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
        lines.append(f'{{"i":{i},"j":{"".join(tokens)},"a":{array}}}')
        cells.append([str(i), spaced, literal])
    cols = tuple(Column(n, "x") for n in ("i", "j", "a"))
    pg = QueryResult(cols, tuple(rows))
    want = {
        "csv": [["i", "j", "a"], *cells],
        "json": "[\n  " + ",\n  ".join(lines) + "\n]\n",
        "ndjson": "\n".join(lines) + "\n",
    }
    out: dict[str, bool] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for fmt in FORMATS:
            dest = Path(tmp) / f"s.{fmt}"
            export_pages([pg], dest, fmt)
            data = dest.read_bytes()
            got = parse_csv(data) if fmt == "csv" else data.decode("utf-8")
            out[f"fijo:texto_servidor:{fmt}"] = got == want[fmt]
            copied = render_selection(["i", "j", "a"], rows, fmt)
            if fmt == "csv":
                reader = csv.reader(io.StringIO(copied, newline=""), strict=True)
                ok = list(reader) == want[fmt]
            else:
                ok = copied + "\n" == want[fmt]
            out[f"fijo:texto_servidor:portapapeles:{fmt}"] = ok
    for i, line in enumerate(lines):
        try:
            json.loads(line, parse_float=str, parse_constant=_no_const)
            out[f"texto_servidor{i}:json_valido"] = True
        except ValueError:
            out[f"texto_servidor{i}:json_valido"] = False
    return out


_PERF_SCRIPT = """
import resource, sys, time
sys.path[:0] = sys.argv[1:3]
from tdb_contracts import Column, QueryResult
from tdb_export import export_pages
rows = int(sys.argv[3]); out = sys.argv[4]
cols = (Column("id", "int"), Column("t", "text"), Column("v", "float"))
def pages():
    for s in range(0, rows, 1000):
        end = min(s + 1000, rows)
        rws = tuple((i, f"fila {i}, con \\"q\\"", i * 0.5) for i in range(s, end))
        yield QueryResult(cols, rws)
base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
t = time.monotonic()
rep = export_pages(pages(), out, "csv")
dt = time.monotonic() - t
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
print(rep.rows, round(dt, 2), (peak - base) / 1024)
"""


def perf(rows: int = PERF_ROWS) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        proc = subprocess.run(  # noqa: S603
            [
                sys.executable,
                "-I",
                "-c",
                _PERF_SCRIPT,
                str(SRC),
                str(CONTRACTS),
                str(rows),
                str(Path(tmp) / "grande.csv"),
            ],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    n, secs, mb = proc.stdout.split() if proc.returncode == 0 else ("0", "0", "inf")
    return {"rows": int(n), "seconds": float(secs), "peak_mb": float(mb), "limit_mb": PERF_LIMIT_MB}


def run(cases: int = CASES, with_perf: bool = False) -> dict[str, Any]:
    rng = random.Random(SEED)
    checks: dict[str, bool] = {}
    for i in range(cases):
        checks.update(_case_checks(i, rng))
    checks.update(_fixed_checks())
    checks.update(_selection_checks())
    checks.update(_server_text_checks())
    result_perf = None
    if with_perf:
        result_perf = perf()
        checks["rendimiento:pico_memoria"] = (
            result_perf["rows"] == PERF_ROWS and result_perf["peak_mb"] < PERF_LIMIT_MB
        )
    failed = [k for k, v in checks.items() if not v]
    report: dict[str, Any] = {
        "total": len(checks),
        "passed": len(checks) - len(failed),
        "rate": (len(checks) - len(failed)) / len(checks),
        "threshold": THRESHOLD,
        "failed": failed,
    }
    if result_perf is not None:
        report["perf"] = result_perf
    return report


def main() -> int:
    from datetime import datetime as _dt

    report = run(with_perf=True)
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({**report, "ts": _dt.now(UTC).isoformat()}, ensure_ascii=False) + "\n")
    print(f"export evals: {report['passed']}/{report['total']} (umbral {report['threshold']:.0%})")
    p = report.get("perf")
    if p:
        print(f"  rendimiento: {p['rows']} filas en {p['seconds']} s, pico {p['peak_mb']:.1f} MB")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= report["threshold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
