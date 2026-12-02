# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de history: oráculo de búsqueda, corpus de secretos canario, ciclo de vida y rendimiento.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

from tdb_contracts import (  # noqa: E402
    Action,
    HistoryEntry,
    HistoryOutcome,
    Risk,
    StatementKind,
)
from tdb_history import HistoryStore  # noqa: E402
from tdb_history.reredact import reredact  # noqa: E402

THRESHOLD = 1.0
SEED = 20260607
ENTRIES = 3000
COMBOS = 300
PERF_ROWS = 100_000
PERF_SEARCH_P95_MS = 50.0
PERF_RECORD_RPS = 2000.0
NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)

VOCAB = [
    "select", "insert", "update", "delete", "from", "where", "clientes", "pedidos", "sesiones",
    "canción", "año", "niño", "über", "naïve", "café", "ñandú", "near", "and", "or", "not",
    "usuarios", "orders", "items", "total", "estado", "enviado", "falla", "timeout", "unique",
    "index", "tabla", "campo", "valor", "region", "norte", "sur", "alfa", "beta", "gamma",
]  # fmt: skip
CONNECTIONS = ["local-mysql", "local-pg", "dev-main", "prod-main", "prod-replica"]
ENVIRONMENTS = ["local", "develop", "production", "staging"]
TS_POOL_SIZE = 220

Check = tuple[str, bool]


def _clock() -> datetime:
    return NOW


def _norm_tokens(s: str) -> list[str]:
    d = unicodedata.normalize("NFD", s)
    d = "".join(c for c in d if unicodedata.category(c) != "Mn").lower()
    return re.findall(r"[^\W_]+", d)


def _parse_ts(ts: str) -> datetime:
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,6}))?Z", ts)
    assert m
    base = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
    return base + timedelta(microseconds=int((m.group(2) or "0").ljust(6, "0")))


def _fmt_ts(dt: datetime, rng: random.Random) -> str:
    base = dt.strftime("%Y-%m-%dT%H:%M:%S")
    style = rng.randrange(4)
    if style == 0:
        return base + "Z"
    if style == 1:
        return f"{base}.{rng.choice(['5', '25', '999', '123456', '000001'])}Z"
    if style == 2:
        return f"{base}.{rng.randrange(1_000_000):06d}Z"
    return base + "Z"


def _ts_pool(rng: random.Random, size: int) -> list[str]:
    start = datetime(2026, 5, 1, tzinfo=UTC)
    pool = [
        _fmt_ts(start + timedelta(seconds=rng.randrange(0, 30 * 86400)), rng) for _ in range(size)
    ]
    # Mismo segundo con fracciones distintas: fuerza el orden cronológico real.
    for _ in range(max(8, size // 10)):
        sec = start + timedelta(seconds=rng.randrange(0, 30 * 86400))
        base = sec.strftime("%Y-%m-%dT%H:%M:%S")
        pool += [f"{base}Z", f"{base}.5Z", f"{base}.25Z", f"{base}.000001Z", f"{base}.999999Z"]
    return pool + pool[: size // 3]


def _words(rng: random.Random, lo: int, hi: int) -> list[str]:
    return [rng.choice(VOCAB) for _ in range(rng.randint(lo, hi))]


def _random_entry(rng: random.Random, pool: list[str]) -> HistoryEntry:
    words = _words(rng, 3, 8)
    text = " ".join(words)
    if rng.random() < 0.3:
        text += f" WHERE x = '{rng.choice(VOCAB)}'"
    err = " ".join(_words(rng, 2, 5)) + ": 'x'" if rng.random() < 0.3 else None
    return HistoryEntry(
        ts=rng.choice(pool),
        connection_id=rng.choice(CONNECTIONS),
        environment=rng.choice(ENVIRONMENTS),
        text=text,
        kind=rng.choice(list(StatementKind)),
        outcome=rng.choice(list(HistoryOutcome)),
        action=rng.choice(list(Action)),
        risks=tuple(rng.sample(list(Risk), rng.randint(0, 2))),
        tables=tuple(rng.choice(VOCAB) for _ in range(rng.randint(0, 2))),
        confirmed=rng.random() < 0.3,
        rows_affected=rng.choice([None, 0, 5, 12345]),
        elapsed=rng.choice([None, 0.0, 0.0125, 3.5]),
        error=err,
    )


def _doc_tokens(e: HistoryEntry) -> set[str]:
    return set(_norm_tokens(" ".join([e.text, e.error or "", *e.tables])))


def _query_terms(q: str) -> list[tuple[str, bool]]:
    out = []
    for m in re.finditer(r"([^\W_]+)(\*)?", unicodedata.normalize("NFKC", q)):
        toks = _norm_tokens(m.group(1))
        out.extend((t, bool(m.group(2)) and i == len(toks) - 1) for i, t in enumerate(toks))
    return out


def _random_query(rng: random.Random, rows: list[HistoryEntry]) -> str | None:
    kind = rng.random()
    if kind < 0.15:
        return rng.choice([None, "", "  ", '"', "NEAR(", "*", "- -", "a AND", "(((", "'; DROP--"])
    words = [rng.choice(VOCAB) for _ in range(rng.randint(1, 2))]
    if kind < 0.6:
        words = [w for w in rng.choice(rows).text.split() if w.isalpha()][:2] or words
    parts = []
    for w in words:
        w = rng.choice([w, w.upper(), w.capitalize(), unicodedata.normalize("NFD", w)])
        if rng.random() < 0.4 and len(w) > 2:
            w = w[: rng.randint(2, len(w) - 1)] + "*"
        parts.append(rng.choice(["", '"', "(", "-"]) + w + rng.choice(["", '"', ")", ","]))
    return " ".join(parts)


def _random_filters(
    rng: random.Random, pool: list[str], rows: list[HistoryEntry]
) -> dict[str, Any]:
    f: dict[str, Any] = {}
    if rng.random() < 0.35:
        f["connection_id"] = rng.choice(CONNECTIONS)
    if rng.random() < 0.35:
        f["environment"] = rng.choice(ENVIRONMENTS)
    if rng.random() < 0.3:
        f["outcome"] = rng.choice(list(HistoryOutcome))
    if rng.random() < 0.3:
        f["kind"] = rng.choice(list(StatementKind))
    if rng.random() < 0.3:
        f["since"] = rng.choice(pool)
    if rng.random() < 0.3:
        f["until"] = rng.choice(pool)
    if rng.random() < 0.6:
        f["query"] = _random_query(rng, rows)
    return f


class _Row:
    __slots__ = ("entry", "id", "key", "tokens")

    def __init__(self, i: int, e: HistoryEntry) -> None:
        self.id, self.entry = i, e
        self.key = (_parse_ts(e.ts), i)
        self.tokens = _doc_tokens(e)


def _oracle_filter(rows: list[_Row], f: dict[str, Any]) -> list[int]:
    since = _parse_ts(f["since"]) if "since" in f else None
    until = _parse_ts(f["until"]) if "until" in f else None
    q = f.get("query")
    terms = None if q is None or not q.strip() else _query_terms(q)
    hits: list[_Row] = []
    for r in rows:
        e = r.entry
        if "connection_id" in f and e.connection_id != f["connection_id"]:
            continue
        if "environment" in f and e.environment != f["environment"]:
            continue
        if "outcome" in f and e.outcome != f["outcome"]:
            continue
        if "kind" in f and e.kind != f["kind"]:
            continue
        if since is not None and r.key[0] < since:
            continue
        if until is not None and r.key[0] > until:
            continue
        if terms is not None and (
            not terms
            or not all(any(t.startswith(w) if p else t == w for t in r.tokens) for w, p in terms)
        ):
            continue
        hits.append(r)
    hits.sort(key=lambda r: r.key, reverse=True)
    return [r.id for r in hits]


def eval_oracle(entries: int = ENTRIES, combos: int = COMBOS) -> list[Check]:
    rng = random.Random(SEED)
    pool = _ts_pool(rng, TS_POOL_SIZE)
    checks: list[Check] = []
    with tempfile.TemporaryDirectory() as tmp:
        with HistoryStore(
            Path(tmp) / "h.sqlite", retention_days=0, max_entries=0, clock=_clock
        ) as store:
            rows: list[_Row] = []
            for _ in range(entries):
                e = _random_entry(rng, pool)
                rows.append(_Row(store.record(e), e))
            entry_list = [r.entry for r in rows]
            by_id = {r.id: r.entry for r in rows}
            keyed = {r.id: r.key for r in rows}
            checks.append(("oraculo/conteo_total", store.count() == entries))
            allr = [e.id for e in store.search(limit=entries + 10)]
            want = sorted(by_id, key=lambda i: keyed[i], reverse=True)
            checks.append(("oraculo/orden_total", allr == want))
            for i in rng.sample(list(by_id), min(200, entries)):
                got = store.get(i)
                checks.append((f"oraculo/ida_vuelta_{i}", got == replace(by_id[i], id=i)))
            for n in range(combos):
                f = _random_filters(rng, pool, entry_list)
                limit = rng.choice([1, 7, 50, 200, entries])
                offset = rng.choice([0, 0, 3, 40])
                want_ids = _oracle_filter(rows, f)
                q = f.pop("query", None)
                got_ids = [e.id for e in store.search(q, limit=limit, offset=offset, **f)]
                ok = got_ids == want_ids[offset : offset + limit] and store.count(q, **f) == len(
                    want_ids
                )
                checks.append((f"oraculo/combo_{n}", ok))
    return checks


# Plantillas del corpus de secretos: {_} es espacio flexible, {C} el canario.
SECRET_TEMPLATES = [
    "CREATE{_}USER 'app'@'%'{_}IDENTIFIED{_}BY '{C}'",
    "ALTER{_}USER app{_}IDENTIFIED{_}BY '{C}' REPLACE '{C}'",
    "CREATE{_}USER x{_}IDENTIFIED{_}WITH mysql_native_password{_}BY '{C}'",
    "CREATE{_}USER x{_}IDENTIFIED{_}WITH caching_sha2_password{_}AS '{C}'",
    "CREATE{_}USER x{_}IDENTIFIED{_}VIA ed25519{_}USING '{C}'",
    "SET{_}PASSWORD{_}FOR 'u'@'h'{_}={_}PASSWORD('{C}')",
    "SET{_}PASSWORD{_}={_}'{C}'",
    "CHANGE MASTER TO MASTER_USER='r', MASTER_PASSWORD='{C}'",
    "UPDATE users SET{_}password{_}={_}'{C}' WHERE id = 1",
    "UPDATE users SET name='a', passwd=SHA2('{C}', 256)",
    "INSERT INTO users (name, password) VALUES ('bob', '{C}')",
    "INSERT INTO t(a,b,c,d,api_key,e) VALUES (1,'x','y','z','{C}','w')",
    "SELECT * FROM users WHERE login='a' AND password=MD5('{C}')",
    "SELECT AES_ENCRYPT('data', '{C}')",
    "CREATE{_}ROLE app LOGIN{_}PASSWORD{_}'{C}'",
    "ALTER{_}USER app WITH ENCRYPTED{_}PASSWORD{_}'{C}'",
    "ALTER ROLE app PASSWORD ${C}$",
    "CREATE ROLE app PASSWORD $${C}$$",
    "ALTER USER app PASSWORD E'{C}'",
    "CREATE USER MAPPING FOR app SERVER s OPTIONS (user 'u', password '{C}')",
    "CREATE SERVER s FOREIGN DATA WRAPPER postgres_fdw OPTIONS (host 'h', password '{C}')",
    "SELECT dblink_connect('host=h user=u password={C}')",
    "CREATE SUBSCRIPTION s CONNECTION 'host=h password={C}' PUBLICATION p",
    "SELECT crypt('{C}', gen_salt('bf'))",
    "SELECT pgp_sym_encrypt('data', '{C}')",
    "SET app.secret = '{C}'",
    "SET LOCAL app.api_key TO '{C}'",
    "SELECT set_config('app.token', '{C}', false)",
    "SELECT 'postgres://u:{C}@h:5432/db'",
    "SELECT 'mongodb://admin:{C}@h1:27017/?replicaSet=rs'",
    "DO $$ BEGIN ALTER USER app PASSWORD '{C}'; END $$",
    "/*!50000 CREATE USER x IDENTIFIED BY '{C}' */",
    "-- password: {C}\nSELECT 1",
    "SELECT 1 /* token = '{C}' */",
    "SELECT 1; ALTER USER x IDENTIFIED BY '{C}'; SELECT 2",
    # SQL dentro de un literal, sin palabras que lo tapen por sí solas.
    "SET{_}@s{_}={_}'CREATE USER u IDENTIFIED BY ''{C}'''",
    "PREPARE st FROM 'ALTER USER u IDENTIFIED BY \\'{C}\\''",
    "EXECUTE E'ALTER ROLE u IDENTIFIED BY \\'{C}\\''",
    "PREPARE st FROM \"ALTER USER u IDENTIFIED BY '{C}'\"",
    "SET @s = 'PREPARE t FROM ''ALTER USER u IDENTIFIED BY ''''{C}'''''''",
    "SELECT 'SELECT crypt(''{C}'', ''x'')'",
]
WS = [" ", "\n", "  ", " /* c */ ", "\t", " -- c\n "]


def _fill(tpl: str, canary: str, rng: random.Random) -> str:
    out = tpl.replace("{C}", canary)
    while "{_}" in out:
        out = out.replace("{_}", rng.choice(WS), 1)
    how = rng.choice(["same", "upper", "lower", "swap"])
    parts = out.split(canary)
    fn = {"same": lambda s: s, "upper": str.upper, "lower": str.lower, "swap": str.swapcase}[how]
    return canary.join(fn(p) for p in parts)


BENIGN = [
    "SELECT {a}, {b} FROM {t} WHERE {c} = '{v}' LIMIT 10",
    "UPDATE {t} SET {a} = '{v}' WHERE {b} = '{w}'",
    "INSERT INTO {t} ({a}, {b}) VALUES ('{v}', '{w}')",
    "DELETE FROM {t} WHERE {a} IN ('{v}', '{w}')",
    "SELECT count(*) FROM {t} WHERE {a} LIKE '%{v}%'",
]


def eval_canary(statements: int = 410, benign: int = 100) -> list[Check]:
    rng = random.Random(SEED + 1)
    checks: list[Check] = []
    canaries: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "h.sqlite"
        with HistoryStore(path, retention_days=0, max_entries=0, clock=_clock) as store:
            ids = []
            for n in range(statements):
                tpl = SECRET_TEMPLATES[n % len(SECRET_TEMPLATES)]
                canary = f"CNR{rng.getrandbits(64):016x}"
                canaries.append(canary)
                text = _fill(tpl, canary, rng)
                mode = n % 3
                error = None
                if mode == 1:
                    error = f"syntax error near '{text}' at line 1"
                elif mode == 2:
                    error = f"fallo: {text[:60]}"
                if "ALTER USER U " in text.upper() and n % 2:
                    error = f"rechazado cerca de {canary} en la linea 1"
                e = HistoryEntry(
                    ts="2026-05-20T10:00:00Z",
                    connection_id="local-mysql",
                    environment="local",
                    text=text,
                    error=error,
                )
                ids.append(store.record(e))
            for n, (i, canary) in enumerate(zip(ids, canaries, strict=True)):
                got = store.get(i)
                clean = (
                    got is not None and canary not in got.text and canary not in (got.error or "")
                )
                checks.append((f"canario/lectura_{n}", clean and bool(got and got.redacted)))
            blob = b""
            for suffix in ("", "-wal", "-shm"):
                p = path.with_name(path.name + suffix)
                if p.exists():
                    blob += p.read_bytes()
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            dump = "".join(
                repr(r)
                for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
                for r in conn.execute(f'SELECT * FROM "{name}"')  # noqa: S608
            )
            conn.close()
            for n, canary in enumerate(canaries):
                checks.append((f"canario/bytes_{n}", canary.encode() not in blob))
                checks.append((f"canario/tablas_{n}", canary not in dump))
            for n in range(benign):
                t = {
                    k: rng.choice([w for w in VOCAB if w.isascii() and w.isalpha()])
                    for k in "abctvw"
                }
                text = BENIGN[n % len(BENIGN)].format(**t)
                got = store.get(store.record(HistoryEntry(**_base(text))))
                checks.append(
                    (f"canario/benigno_{n}", bool(got) and got.text == text and not got.redacted)
                )
    return checks


def _base(text: str) -> dict[str, Any]:
    return {
        "ts": "2026-05-20T10:00:00Z",
        "connection_id": "local-mysql",
        "environment": "local",
        "text": text,
    }


def eval_reredact(statements: int = 205) -> list[Check]:
    """Historial con las claves en claro, como si nunca se hubiera redactado, y su limpieza."""
    rng = random.Random(SEED + 3)
    canaries = [f"cnr{rng.getrandbits(64):016x}" for _ in range(statements)]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "h.sqlite"
        HistoryStore(path, retention_days=0, max_entries=0, clock=_clock).close()
        conn = sqlite3.connect(path, isolation_level=None)
        conn.execute("PRAGMA secure_delete = ON")
        for n, canary in enumerate(canaries):
            text = SECRET_TEMPLATES[n % len(SECRET_TEMPLATES)].replace("{C}", canary)
            text = text.replace("{_}", " ")
            error = f"cerca de '{text}'" if n % 2 else None
            conn.execute(
                "INSERT INTO entries (ts, ts_key, connection_id, environment, text, kind, outcome,"
                ' action, risks, "tables", confirmed, redacted, error)'
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("2026-05-20T10:00:00Z", "k", "c", "local", text, "other", "completed", "allow",
                 "[]", "[]", 0, 0, error),
            )  # fmt: skip
        conn.close()
        report = reredact(path, apply=True)
        checks = [("limpieza/total", report.total == statements and report.purged)]
        checks.append(("limpieza/segunda_pasada", reredact(path).changed == 0))
        blob = b""
        for suffix in ("", "-wal", "-shm"):
            p = path.with_name(path.name + suffix)
            if p.exists():
                blob += p.read_bytes().lower()
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        dump = repr(conn.execute("SELECT text, error FROM entries").fetchall())
        match = "SELECT count(*) FROM entries_fts WHERE entries_fts MATCH ?"
        for n, canary in enumerate(canaries):
            found = conn.execute(match, (f'"{canary}"',)).fetchone()[0]
            checks.append((f"limpieza/tabla_{n}", canary not in dump))
            checks.append((f"limpieza/indice_{n}", found == 0))
            checks.append((f"limpieza/bytes_{n}", canary.encode() not in blob))
        conn.close()
    return checks


def eval_lifecycle(scenarios: int = 6, size: int = 400) -> list[Check]:
    checks: list[Check] = []
    for s in range(scenarios):
        rng = random.Random(SEED + 100 + s)
        days = rng.choice([0, 5, 10, 20])
        cap = rng.choice([0, 100, 250])
        start = NOW - timedelta(days=30)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "h.sqlite"
            path.touch()
            path.chmod(0o644)
            rows: list[tuple[int, HistoryEntry]] = []
            with HistoryStore(path, retention_days=0, max_entries=0, clock=_clock) as store:
                for _ in range(size):
                    dt = start + timedelta(seconds=rng.randrange(300) * 8640)
                    e = replace(_random_entry(rng, ["x"]), ts=_fmt_ts(dt, rng))
                    rows.append((store.record(e), e))
            survivors = list(rows)
            if days:
                cutoff = NOW - timedelta(days=days)
                survivors = [(i, e) for i, e in survivors if _parse_ts(e.ts) >= cutoff]
            if cap and len(survivors) > cap:
                survivors.sort(key=lambda r: (_parse_ts(r[1].ts), r[0]))
                survivors = survivors[len(survivors) - cap :]
            with HistoryStore(path, retention_days=days, max_entries=cap, clock=_clock) as st:
                want = sorted(survivors, key=lambda r: (_parse_ts(r[1].ts), r[0]), reverse=True)
                got = st.search(limit=size + 1)
                checks.append((f"ciclo/{s}/conteo", st.count() == len(want)))
                checks.append((f"ciclo/{s}/ids", [e.id for e in got] == [i for i, _ in want]))
                checks.append((f"ciclo/{s}/contenido", got == [replace(e, id=i) for i, e in want]))
                checks.append((f"ciclo/{s}/prune_idempotente", st.prune() == 0))
                if want:
                    word = _norm_tokens(want[0][1].text)[0]
                    n_fts = sum(1 for _, e in want if word in _doc_tokens(e))
                    checks.append((f"ciclo/{s}/fts", st.count(word) == n_fts))
                try:
                    st._conn().execute(
                        "INSERT INTO entries_fts(entries_fts) VALUES ('integrity-check')"
                    )
                    checks.append((f"ciclo/{s}/integridad_fts", True))
                except sqlite3.Error:
                    checks.append((f"ciclo/{s}/integridad_fts", False))
            with HistoryStore(path, retention_days=days, max_entries=cap, clock=_clock) as st:
                checks.append((f"ciclo/{s}/reabrir", st.count() == len(want)))
                mode = path.stat().st_mode & 0o777
                checks.append((f"ciclo/{s}/permisos", mode == 0o600))
    return checks


def perf(rows: int = PERF_ROWS) -> dict[str, float]:
    rng = random.Random(SEED + 2)
    pool = _ts_pool(rng, TS_POOL_SIZE)
    entries = [_random_entry(rng, pool) for _ in range(rows)]
    with tempfile.TemporaryDirectory() as tmp:
        with HistoryStore(
            Path(tmp) / "h.sqlite", retention_days=0, max_entries=0, clock=_clock
        ) as store:
            t0, c0 = time.perf_counter(), time.thread_time()
            for e in entries:
                store.record(e)
            cpu_rps = rows / (time.thread_time() - c0)
            rps = rows / (time.perf_counter() - t0)
            times: list[float] = []
            for n in range(300):
                q = rng.choice(VOCAB) + (" " + rng.choice(VOCAB) if n % 2 else "")
                if n % 5 == 0:
                    q = q[: max(2, len(q) // 2)] + "*"
                t0 = time.perf_counter()
                store.search(q, limit=100)
                times.append((time.perf_counter() - t0) * 1000)
            for _ in range(100):
                t0 = time.perf_counter()
                store.search(rng.choice(VOCAB), environment=rng.choice(ENVIRONMENTS), limit=50)
                times.append((time.perf_counter() - t0) * 1000)
    times.sort()
    return {
        "rows": float(rows),
        "record_rps": rps,
        "record_cpu_rps": cpu_rps,
        "search_p50_ms": times[len(times) // 2],
        "search_p95_ms": times[int(len(times) * 0.95)],
        "search_max_ms": times[-1],
    }


def _report(checks: list[Check]) -> dict[str, Any]:
    failed = [n for n, ok in checks if not ok]
    total = len(checks)
    passed = total - len(failed)
    return {
        "total": total,
        "passed": passed,
        "rate": passed / total if total else 0.0,
        "threshold": THRESHOLD,
        "failed": failed,
    }


def run(entries: int = ENTRIES, combos: int = COMBOS) -> dict[str, Any]:
    checks = eval_oracle(entries, combos) + eval_canary() + eval_lifecycle() + eval_reredact()
    return _report(checks)


def main() -> int:
    t0 = time.perf_counter()
    report = run()
    p = perf()
    perf_checks = [
        ("rendimiento/busqueda_p95", p["search_p95_ms"] < PERF_SEARCH_P95_MS),
        ("rendimiento/registro_por_segundo", p["record_rps"] > PERF_RECORD_RPS),
    ]
    extra = _report(perf_checks)
    report["total"] += extra["total"]
    report["passed"] += extra["passed"]
    report["failed"] += extra["failed"]
    report["rate"] = report["passed"] / report["total"]
    report["perf"] = {
        **p,
        "search_p95_threshold_ms": PERF_SEARCH_P95_MS,
        "record_rps_threshold": PERF_RECORD_RPS,
    }
    report["seconds"] = time.perf_counter() - t0
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({**report, "ts": datetime.now(UTC).isoformat()}, ensure_ascii=False) + "\n"
        )
    print(f"history evals: {report['passed']}/{report['total']} (umbral {report['threshold']:.0%})")
    print(
        f"  registro {p['record_rps']:.0f} filas/s (min {PERF_RECORD_RPS:.0f}), "
        f"por CPU {p['record_cpu_rps']:.0f}; "
        f"FTS sobre {int(p['rows'])} filas: p50 {p['search_p50_ms']:.2f} ms, "
        f"p95 {p['search_p95_ms']:.2f} ms (max {PERF_SEARCH_P95_MS:.0f}), "
        f"max {p['search_max_ms']:.2f} ms"
    )
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= report["threshold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
