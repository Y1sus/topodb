# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de schemadiff: snapshots aleatorios con mutaciones conocidas y propiedades de diff.
# ruff: noqa: S311
from __future__ import annotations

import copy
import json
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

from tdb_contracts import (  # noqa: E402
    ChangeKind,
    ColumnSchema,
    Engine,
    ForeignKeySchema,
    IndexSchema,
    SchemaSnapshot,
    TableSchema,
)
from tdb_schemadiff import diff_snapshots, is_rename, summarize  # noqa: E402
from tdb_schemadiff.normalize import (  # noqa: E402
    normalize_action,
    normalize_default,
    normalize_extra,
    normalize_type,
)

K = ChangeKind
THRESHOLD = 1.0
SEED = 20260601
CASES = 340
MIXED_DIV = 4
PERF_LIMIT_S = 2.0

# La primera variante de cada clase de tipo es la forma canónica normalizada.
TYPES_MY = {
    "int": ["int", "int(11)", "INT(10)", "integer", "int( 11 )"],
    "bigint": ["bigint", "bigint(20)", "BIGINT"],
    "tinyint1": ["tinyint(1)", "TINYINT(1)"],
    "tinyint": ["tinyint", "tinyint(4)"],
    "varchar255": ["varchar(255)", "VARCHAR(255)", " varchar( 255 )"],
    "varchar64": ["varchar(64)", "VARCHAR( 64 )"],
    "decimal": ["decimal(10,2)", "DECIMAL(10, 2)"],
    "text": ["text", "TEXT"],
    "datetime": ["datetime", "DATETIME"],
    "enum": ["enum('a','b')", "ENUM('a', 'b')"],
    "enumcase": ["enum('A','b')"],
    "intu": ["int unsigned", "int(10) unsigned", "INT(10)  UNSIGNED"],
}
TYPES_PG = {
    "integer": ["integer", "int", "int4", "INTEGER"],
    "bigint": ["bigint", "int8", "BIGINT"],
    "smallint": ["smallint", "int2"],
    "boolean": ["boolean", "bool", "BOOL"],
    "text": ["text"],
    "varchar255": ["varchar(255)", "VARCHAR(255)", "varchar( 255 )"],
    "varchar64": ["varchar(64)", "VARCHAR( 64 )"],
    "numeric": ["numeric(10,2)", "NUMERIC(10, 2)"],
    "timestamp": ["timestamp", "TIMESTAMP"],
    "intarr": ["integer[]", "int4[]"],
}
TYPE_POOL = {Engine.MYSQL: TYPES_MY, Engine.MARIADB: TYPES_MY, Engine.POSTGRESQL: TYPES_PG}
DEFAULTS = {
    "none": [None],
    "num0": ["0", " 0"],
    "lit0": ["'0'", '"0"'],
    "num1": ["1"],
    "litabc": ["'abc'", '"abc"'],
    "litABC": ["'ABC'"],
    "kwts": ["CURRENT_TIMESTAMP", "current_timestamp()", "Current_Timestamp"],
    "kwnull": ["NULL", "null"],
}
DEFAULT_CANON = {
    "none": "sin default",
    "num0": "DEFAULT 0",
    "lit0": "DEFAULT '0'",
    "num1": "DEFAULT 1",
    "litabc": "DEFAULT 'abc'",
    "litABC": "DEFAULT 'ABC'",
    "kwts": "DEFAULT current_timestamp",
    "kwnull": "DEFAULT null",
}
EXTRAS = {
    "": ["", " "],
    "ai": ["auto_increment", "AUTO_INCREMENT", " auto_increment "],
    "ou": ["on update CURRENT_TIMESTAMP", "ON UPDATE  current_timestamp"],
}
EXTRA_CANON = {"": "sin extra", "ai": "auto_increment", "ou": "on update current_timestamp"}
ACTIONS_MY = {
    "na": [None, "NO ACTION", "RESTRICT", "restrict"],
    "casc": ["CASCADE", "cascade"],
    "setn": ["SET NULL"],
}
ACTIONS_PG = {
    "na": [None, "NO ACTION", "no  action"],
    "restrict": ["RESTRICT"],
    "casc": ["CASCADE", "cascade"],
    "setn": ["SET NULL"],
}
ACTION_POOL = {Engine.MYSQL: ACTIONS_MY, Engine.MARIADB: ACTIONS_MY, Engine.POSTGRESQL: ACTIONS_PG}
ENGINES = (Engine.MYSQL, Engine.POSTGRESQL, Engine.MYSQL, Engine.POSTGRESQL, Engine.MARIADB)
WORDS = ("Users", "orders", "item", "log", "Cfg", "pay")
COLWORDS = ("name", "Total", "created", "flag", "note", "qty")
MUTATIONS = (
    "add_table", "drop_table", "add_col", "drop_col", "chg_type", "chg_null", "chg_default",
    "chg_extra", "chg_pk", "add_idx", "drop_idx", "chg_idx", "rename_idx", "add_fk", "drop_fk",
    "chg_fk", "rename_fk",
)  # fmt: skip
FLIP = {
    K.TABLE_ONLY_LEFT: K.TABLE_ONLY_RIGHT,
    K.TABLE_ONLY_RIGHT: K.TABLE_ONLY_LEFT,
    K.COLUMN_ONLY_LEFT: K.COLUMN_ONLY_RIGHT,
    K.COLUMN_ONLY_RIGHT: K.COLUMN_ONLY_LEFT,
    K.INDEX_ONLY_LEFT: K.INDEX_ONLY_RIGHT,
    K.INDEX_ONLY_RIGHT: K.INDEX_ONLY_LEFT,
    K.FOREIGN_KEY_ONLY_LEFT: K.FOREIGN_KEY_ONLY_RIGHT,
    K.FOREIGN_KEY_ONLY_RIGHT: K.FOREIGN_KEY_ONLY_LEFT,
}
KIND_ORDER = {k: i for i, k in enumerate(ChangeKind)}


class Namer:
    def __init__(self) -> None:
        self.n = 0

    def _next(self) -> int:
        self.n += 1
        return self.n

    def table(self, rng: random.Random) -> str:
        return f"{rng.choice(WORDS)}_{self._next()}"

    def col(self, rng: random.Random) -> str:
        return f"{rng.choice(COLWORDS)}_{self._next()}"

    def obj(self, prefix: str) -> str:
        return f"{prefix}_{self._next()}"


def _new_col(rng: random.Random, engine: Engine) -> dict[str, Any]:
    return {
        "t": rng.choice(list(TYPE_POOL[engine])),
        "n": rng.random() < 0.5,
        "d": rng.choice(list(DEFAULTS)),
        "x": rng.choice(list(EXTRAS)),
    }


def _idx_sig(cols: list[str], unique: bool) -> tuple[Any, ...]:
    return ("i", tuple(cols), unique)


def _fk_sig(f: dict[str, Any]) -> tuple[Any, ...]:
    return ("f", tuple(f["cols"]), f["rt"], tuple(f["rc"]), f["od"], f["ou"])


def gen_table(rng: random.Random, nm: Namer, engine: Engine) -> dict[str, Any]:
    cols = {"id": _new_col(rng, engine)}
    cols["id"]["n"] = False
    for _ in range(rng.randint(5, 8)):
        cols[nm.col(rng)] = _new_col(rng, engine)
    names = list(cols)
    pk_roll = rng.random()
    pk = ["id"] if pk_roll < 0.7 else ["id", names[1]] if pk_roll < 0.9 else []
    idx: dict[str, Any] = {}
    seen: set[Any] = set()
    for _ in range(rng.randint(1, 3)):
        c = rng.sample(names[:4], rng.randint(1, 2))
        u = rng.random() < 0.3
        if _idx_sig(c, u) not in seen:
            seen.add(_idx_sig(c, u))
            idx[nm.obj("ix")] = {"cols": c, "u": u}
    return {"cols": cols, "pk": pk, "idx": idx, "fks": {}}


def _rand_fk(
    rng: random.Random, nm: Namer, engine: Engine, model: dict[str, Any], t: str
) -> dict[str, Any] | None:
    others = [n for n in model if n != t]
    if not others:
        return None
    rt = rng.choice(others)
    actions = list(ACTION_POOL[engine])
    return {
        "cols": [rng.choice(list(model[t]["cols"])[:4])],
        "rt": rt,
        "rc": [rng.choice(list(model[rt]["cols"])[:4])],
        "od": rng.choice(actions),
        "ou": rng.choice(actions),
    }


def gen_model(rng: random.Random, engine: Engine) -> dict[str, Any]:
    nm = Namer()
    tables = {nm.table(rng): gen_table(rng, nm, engine) for _ in range(rng.randint(4, 7))}
    for t, tbl in tables.items():
        seen: set[Any] = set()
        for _ in range(rng.randint(0, 2)):
            f = _rand_fk(rng, nm, engine, tables, t)
            if f and _fk_sig(f) not in seen:
                seen.add(_fk_sig(f))
                tbl["fks"][nm.obj("fk")] = f
    return {"engine": engine, "nm": nm, "tables": tables}


def render(model: dict[str, Any], rng: random.Random) -> SchemaSnapshot:
    engine = model["engine"]
    types = TYPE_POOL[engine]
    actions = ACTION_POOL[engine]
    tables = []
    for tname, t in model["tables"].items():
        cols = [
            ColumnSchema(
                n,
                rng.choice(types[c["t"]]),
                c["n"],
                rng.choice(DEFAULTS[c["d"]]),
                rng.choice(EXTRAS[c["x"]]),
            )
            for n, c in t["cols"].items()
        ]
        idx = [IndexSchema(n, tuple(i["cols"]), i["u"]) for n, i in t["idx"].items()]
        fks = [
            ForeignKeySchema(
                n,
                tuple(f["cols"]),
                f["rt"],
                tuple(f["rc"]),
                rng.choice(actions[f["od"]]),
                rng.choice(actions[f["ou"]]),
            )
            for n, f in t["fks"].items()
        ]
        for lst in (cols, idx, fks):
            rng.shuffle(lst)
        tables.append(TableSchema(tname, tuple(cols), tuple(t["pk"]), tuple(idx), tuple(fks)))
    rng.shuffle(tables)
    return SchemaSnapshot(engine, "db", tuple(tables))


def _fmt_cols(cols: list[str]) -> str:
    return "(" + ", ".join(cols) + ")" if cols else "(ninguna)"


class Mutator:
    def __init__(self, rng: random.Random, orig: dict[str, Any]) -> None:
        self.rng = rng
        self.engine: Engine = orig["engine"]
        self.m = copy.deepcopy(orig)
        self.nm: Namer = self.m["nm"]
        self.tabs: dict[str, Any] = self.m["tables"]
        self.exp: list[tuple[Any, ...]] = []
        self.used: set[tuple[str, str]] = set()
        self.touched: set[str] = set()
        self.fresh: set[str] = set()
        self.done: set[tuple[str, str, str]] = set()
        self.sigs: dict[str, set[Any]] = {
            t: {_idx_sig(i["cols"], i["u"]) for i in tb["idx"].values()}
            | {_fk_sig(f) for f in tb["fks"].values()}
            for t, tb in self.tabs.items()
        }

    def _tables(self) -> list[str]:
        return [t for t in self.tabs if t not in self.fresh]

    def _cols(self) -> list[tuple[str, str]]:
        return [
            (t, c) for t in self._tables() for c in self.tabs[t]["cols"] if (t, c) not in self.used
        ]

    def _droppable(self, t: str, c: str) -> bool:
        tb = self.tabs[t]
        if c in tb["pk"] or any(c in i["cols"] for i in tb["idx"].values()):
            return False
        if any(c in f["cols"] for f in tb["fks"].values()):
            return False
        return not any(
            f["rt"] == t and c in f["rc"] for o in self.tabs.values() for f in o["fks"].values()
        )

    def _mark(self, t: str) -> None:
        self.touched.add(t)

    def _add(self, kind: K, t: str, n_o: str | None, n_m: str | None, lt: Any, rt: Any) -> bool:
        self.exp.append((kind, t, n_o, n_m, lt, rt))
        return True

    def apply(self, name: str) -> bool:
        return getattr(self, f"m_{name}")()

    def m_add_table(self) -> bool:
        name = self.nm.table(self.rng)
        tb = gen_table(self.rng, self.nm, self.engine)
        self.tabs[name] = tb
        self.sigs[name] = set()
        self.fresh.add(name)
        self.touched.add(name)
        return self._add(K.TABLE_ONLY_RIGHT, name, None, None, None, None)

    def m_drop_table(self) -> bool:
        cands = [t for t in self._tables() if t not in self.touched]
        if not cands:
            return False
        t = self.rng.choice(cands)
        del self.tabs[t]
        self.touched.add(t)
        return self._add(K.TABLE_ONLY_LEFT, t, None, None, None, None)

    def m_add_col(self) -> bool:
        t = self.rng.choice(self._tables())
        c = self.nm.col(self.rng)
        self.tabs[t]["cols"][c] = _new_col(self.rng, self.engine)
        self.used.add((t, c))
        self._mark(t)
        return self._add(K.COLUMN_ONLY_RIGHT, t, c, c, None, None)

    def m_drop_col(self) -> bool:
        cands = [(t, c) for t, c in self._cols() if self._droppable(t, c)]
        if not cands:
            return False
        t, c = self.rng.choice(cands)
        del self.tabs[t]["cols"][c]
        self.used.add((t, c))
        self._mark(t)
        return self._add(K.COLUMN_ONLY_LEFT, t, c, c, None, None)

    def _chg_col(self, attr: str, pool: dict[str, Any], canon: dict[str, str] | None) -> bool:
        cands = self._cols()
        if not cands:
            return False
        t, c = self.rng.choice(cands)
        col = self.tabs[t]["cols"][c]
        old = col[attr]
        if attr == "n":
            new = not old
            lt, rt = ("NULL" if old else "NOT NULL"), ("NULL" if new else "NOT NULL")
        else:
            new = self.rng.choice([k for k in pool if k != old])
            table_canon = canon or {k: v[0] for k, v in pool.items()}
            lt, rt = table_canon[old], table_canon[new]
        col[attr] = new
        self.used.add((t, c))
        self._mark(t)
        return self._add(K.COLUMN_CHANGED, t, c, c, lt, rt)

    def m_chg_type(self) -> bool:
        cands = self._cols()
        if not cands:
            return False
        return self._chg_col("t", TYPE_POOL[self.engine], None)

    def m_chg_null(self) -> bool:
        return self._chg_col("n", {}, None)

    def m_chg_default(self) -> bool:
        return self._chg_col("d", DEFAULTS, DEFAULT_CANON)

    def m_chg_extra(self) -> bool:
        ok = self._chg_col("x", EXTRAS, EXTRA_CANON)
        if ok:
            self.exp[-1] = (*self.exp[-1][:6], "extra")
        return ok

    def m_chg_pk(self) -> bool:
        cands = [t for t in self._tables() if ("pk", t, "") not in self.done]
        if not cands:
            return False
        t = self.rng.choice(cands)
        tb = self.tabs[t]
        old = list(tb["pk"])
        for _ in range(20):
            new = self.rng.sample(list(tb["cols"]), self.rng.choice([1, 2]))
            if new != old:
                break
        else:
            return False
        tb["pk"] = new
        self.done.add(("pk", t, ""))
        self._mark(t)
        return self._add(K.PRIMARY_KEY_CHANGED, t, None, None, _fmt_cols(old), _fmt_cols(new))

    def _new_idx_shape(self, t: str) -> tuple[list[str], bool] | None:
        for _ in range(20):
            cols = self.rng.sample(list(self.tabs[t]["cols"]), self.rng.randint(1, 2))
            u = self.rng.random() < 0.3
            if _idx_sig(cols, u) not in self.sigs[t]:
                return cols, u
        return None

    def m_add_idx(self) -> bool:
        t = self.rng.choice(self._tables())
        shape = self._new_idx_shape(t)
        if not shape:
            return False
        name = self.nm.obj("ixn")
        self.tabs[t]["idx"][name] = {"cols": shape[0], "u": shape[1]}
        self.sigs[t].add(_idx_sig(*shape))
        self.done.add(("idx", t, name))
        self._mark(t)
        return self._add(K.INDEX_ONLY_RIGHT, t, name, name, None, None)

    def _pick(self, kind: str, field: str) -> tuple[str, str] | None:
        cands = [
            (t, n)
            for t in self._tables()
            for n in self.tabs[t][field]
            if (kind, t, n) not in self.done
        ]
        if not cands:
            return None
        t, n = self.rng.choice(cands)
        self.done.add((kind, t, n))
        self._mark(t)
        return t, n

    def m_drop_idx(self) -> bool:
        pick = self._pick("idx", "idx")
        if not pick:
            return False
        del self.tabs[pick[0]]["idx"][pick[1]]
        return self._add(K.INDEX_ONLY_LEFT, pick[0], pick[1], pick[1], None, None)

    def m_chg_idx(self) -> bool:
        pick = self._pick("idx", "idx")
        if not pick:
            return False
        t, n = pick
        cur = self.tabs[t]["idx"][n]
        flipped = (list(reversed(cur["cols"])), cur["u"])
        if (
            len(cur["cols"]) == 2
            and self.rng.random() < 0.5
            and _idx_sig(*flipped) not in self.sigs[t]
        ):
            shape: tuple[list[str], bool] | None = flipped
        else:
            shape = self._new_idx_shape(t)
        if not shape:
            return False
        self.tabs[t]["idx"][n] = {"cols": shape[0], "u": shape[1]}
        self.sigs[t].add(_idx_sig(*shape))
        return self._add(K.INDEX_CHANGED, t, n, n, None, None)

    def m_rename_idx(self) -> bool:
        pick = self._pick("idx", "idx")
        if not pick:
            return False
        t, n = pick
        new = self.nm.obj("ixr")
        self.tabs[t]["idx"] = {(new if k == n else k): v for k, v in self.tabs[t]["idx"].items()}
        self.done.add(("idx", t, new))
        return self._add(K.INDEX_CHANGED, t, n, new, n, new)

    def m_add_fk(self) -> bool:
        t = self.rng.choice(self._tables())
        for _ in range(20):
            f = _rand_fk(self.rng, self.nm, self.engine, self.tabs, t)
            if f and _fk_sig(f) not in self.sigs[t]:
                break
        else:
            return False
        name = self.nm.obj("fkn")
        self.tabs[t]["fks"][name] = f
        self.sigs[t].add(_fk_sig(f))
        self.done.add(("fk", t, name))
        self._mark(t)
        return self._add(K.FOREIGN_KEY_ONLY_RIGHT, t, name, name, None, None)

    def m_drop_fk(self) -> bool:
        pick = self._pick("fk", "fks")
        if not pick:
            return False
        del self.tabs[pick[0]]["fks"][pick[1]]
        return self._add(K.FOREIGN_KEY_ONLY_LEFT, pick[0], pick[1], pick[1], None, None)

    def m_chg_fk(self) -> bool:
        pick = self._pick("fk", "fks")
        if not pick:
            return False
        t, n = pick
        for _ in range(20):
            f = _rand_fk(self.rng, self.nm, self.engine, self.tabs, t)
            if f and _fk_sig(f) not in self.sigs[t]:
                break
        else:
            return False
        self.tabs[t]["fks"][n] = f
        self.sigs[t].add(_fk_sig(f))
        return self._add(K.FOREIGN_KEY_CHANGED, t, n, n, None, None)

    def m_rename_fk(self) -> bool:
        pick = self._pick("fk", "fks")
        if not pick:
            return False
        t, n = pick
        new = self.nm.obj("fkr")
        self.tabs[t]["fks"] = {(new if k == n else k): v for k, v in self.tabs[t]["fks"].items()}
        self.done.add(("fk", t, new))
        return self._add(K.FOREIGN_KEY_CHANGED, t, n, new, n, new)


def expected_for(exp: list[tuple[Any, ...]], swap: bool) -> dict[tuple[str, str, str | None], Any]:
    out: dict[tuple[str, str, str | None], Any] = {}
    for kind, t, n_o, n_m, lt, rt, *_ in exp:
        if swap:
            kind, name, lt, rt = FLIP.get(kind, kind), n_m, rt, lt
        else:
            name = n_o
        out[(kind.value, t, name)] = None if lt is None else (lt, rt)
    return out


def _canon(c: Any) -> tuple[Any, ...]:
    name = c.left if is_rename(c) else c.name
    return (c.kind, c.table, name, c.left, c.right)


def _mirror(c: Any) -> tuple[Any, ...]:
    kind = FLIP.get(c.kind, c.kind)
    return _canon(type(c)(kind, c.table, c.name, c.right, c.left))


def _sorted_ok(diff: Any) -> bool:
    keys = [(c.table, KIND_ORDER[c.kind], c.name or "") for c in diff.changes]
    return keys == sorted(keys)


def _idempotent(snap: SchemaSnapshot) -> bool:
    e = snap.engine
    for t in snap.tables:
        for c in t.columns:
            nt = normalize_type(e, c.type_name)
            nd = normalize_default(c.default)
            nx = normalize_extra(c.extra)
            if (normalize_type(e, nt), normalize_default(nd), normalize_extra(nx)) != (nt, nd, nx):
                return False
        for f in t.foreign_keys:
            a = normalize_action(e, f.on_delete)
            if normalize_action(e, a) != a:
                return False
    return True


class Report:
    def __init__(self) -> None:
        self.total = 0
        self.failed: list[str] = []

    def check(self, name: str, ok: bool) -> None:
        self.total += 1
        if not ok:
            self.failed.append(name)


def _case(rep: Report, cid: str, rng: random.Random, engine: Engine, plan: list[str]) -> None:
    for _attempt in range(30):
        orig = gen_model(rng, engine)
        mut = Mutator(rng, orig)
        strict = len(plan) <= 3 and len(set(plan)) == 1
        applied = [p for p in plan if mut.apply(p)]
        if applied == plan or (not strict and applied):
            break
    else:
        rep.check(f"{cid}:aplicable", False)
        return
    swap = rng.random() < 0.5
    base_l, base_r = (mut.m, orig) if swap else (orig, mut.m)
    a, b = render(base_l, rng), render(base_r, rng)
    diff = diff_snapshots(a, b)
    want = expected_for(mut.exp, swap)
    got_keys = sorted((c.kind.value, c.table, c.name or "") for c in diff.changes)
    want_keys = sorted((k, t, n or "") for k, t, n in want)
    rep.check(f"{cid}:exacto", got_keys == want_keys)
    got = {(c.kind.value, c.table, c.name): (c.left, c.right) for c in diff.changes}
    rep.check(f"{cid}:texto", all(v is None or got.get(k) == v for k, v in want.items()))
    rep.check(f"{cid}:orden-salida", _sorted_ok(diff))
    rep.check(
        f"{cid}:invariante-al-orden",
        diff_snapshots(render(base_l, rng), render(base_r, rng)) == diff,
    )
    back = diff_snapshots(b, a)
    rep.check(
        f"{cid}:simetria",
        sorted(map(_mirror, diff.changes), key=repr) == sorted(map(_canon, back.changes), key=repr),
    )
    n_extra = sum(1 for e in mut.exp if len(e) > 6)
    rep.check(
        f"{cid}:ignore_extra",
        len(diff_snapshots(a, b, ignore_extra=True).changes) == len(want) - n_extra,
    )
    if want:
        t0 = sorted(want)[0][1]
        ign = diff_snapshots(a, b, ignore_tables=[t0])
        rep.check(
            f"{cid}:ignore_tables",
            len(ign.changes) == sum(1 for c in diff.changes if c.table != t0),
        )
    rep.check(f"{cid}:idempotencia", _idempotent(a) and _idempotent(b))
    for j in range(2):
        r1, r2 = render(orig, rng), render(orig, rng)
        same = diff_snapshots(r1, r2)
        rep.check(f"{cid}:identidad{j}", same.changes == () and sum(summarize(same).values()) == 0)
    rep.check(f"{cid}:identidad-propia", diff_snapshots(a, a).changes == ())


def run(cases: int = CASES) -> dict[str, Any]:
    rep = Report()
    for i in range(cases):
        rng = random.Random(SEED + i)
        kind = MUTATIONS[i % len(MUTATIONS)]
        k = 1 + (i // len(MUTATIONS)) % 3
        _case(rep, f"m{i}-{kind}x{k}", rng, ENGINES[i % len(ENGINES)], [kind] * k)
    for i in range(cases // MIXED_DIV):
        rng = random.Random(SEED + 100_000 + i)
        plan = [m for m in MUTATIONS if rng.random() < 0.35] or [MUTATIONS[i % len(MUTATIONS)]]
        rng.shuffle(plan)
        _case(rep, f"x{i}", rng, ENGINES[(i + 2) % len(ENGINES)], plan)
    passed = rep.total - len(rep.failed)
    return {
        "total": rep.total,
        "passed": passed,
        "rate": passed / rep.total if rep.total else 0.0,
        "threshold": THRESHOLD,
        "failed": rep.failed,
    }


def perf() -> tuple[float, bool]:
    n, ncols = 2000, 30
    changed = set(range(0, n, 10))

    def build(side: int) -> SchemaSnapshot:
        tables = []
        for i in range(n):
            cols = []
            for j in range(ncols):
                tn = ("int(11)", "int") if j % 2 else ("VARCHAR(255)", "varchar(255)")
                tn = tn[side] if side < 2 else tn[0]
                if side == 1 and i in changed and j == 5:
                    tn = "bigint"
                cols.append(ColumnSchema(f"c{j}", tn, j % 3 == 0, "0" if j % 4 == 0 else None))
            idx = (IndexSchema(f"i{i}", ("c1", "c2")),)
            fks = (ForeignKeySchema(f"f{i}", ("c4",), f"t{(i + 1) % n}", ("c0",), "RESTRICT"),)
            tables.append(TableSchema(f"t{i}", tuple(cols), ("c0",), idx, fks))
        return SchemaSnapshot(Engine.MYSQL, "db", tuple(tables))

    left, right = build(0), build(1)
    t0 = time.perf_counter()
    diff = diff_snapshots(left, right)
    elapsed = time.perf_counter() - t0
    ok = len(diff.changes) == len(changed) and all(c.kind == K.COLUMN_CHANGED for c in diff.changes)
    return elapsed, ok


def main() -> int:
    report = run()
    elapsed, perf_ok = perf()
    report["perf_s"] = round(elapsed, 3)
    perf_pass = perf_ok and elapsed < PERF_LIMIT_S
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({**report, "ts": datetime.now(UTC).isoformat()}, ensure_ascii=False) + "\n"
        )
    print(
        f"schemadiff evals: {report['passed']}/{report['total']} "
        f"(umbral {report['threshold']:.0%}); rendimiento 2000x30: {elapsed:.3f}s "
        f"(tope {PERF_LIMIT_S}s, {'ok' if perf_pass else 'FALLA'})"
    )
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= report["threshold"] and perf_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
