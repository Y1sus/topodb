# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de contratos (Connection, Policy, Statement): corpus y mutación automática de campos.
from __future__ import annotations

import copy
import json
import random
import sys
import tomllib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))

from tdb_contracts import (  # noqa: E402
    MAX_CHANGES,
    SCHEMA_VERSION,
    ChangeSet,
    Connection,
    ContractError,
    EditKind,
    HistoryEntry,
    Policy,
    RowChange,
    SchemaSnapshot,
    Statement,
    StatementReport,
)

THRESHOLD = 1.0
SEED = 20260601
N_EDIT_ROUNDTRIP = 200
N_EDIT_MUTATIONS = 300
BAD_VALUES: tuple[Any, ...] = (None, [], 3.5, {"__x": 1})


def _load(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _paths(node: Any, prefix: str = "") -> list[tuple[str, ...]]:
    """Rutas a cada campo (hoja o tabla) de un documento."""
    out: list[tuple[str, ...]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            here = (*(prefix.split(".") if prefix else ()), key)
            out.append(here)
            out.extend(_paths(value, ".".join(here)))
    return out


def _get(doc: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    for key in keys:
        doc = doc[key]
    return doc


KINDS: dict[str, dict[str, Any]] = {
    "connection": {
        "cls": Connection,
        "valid": "valid",
        "invalid": "invalid",
        "required": {"id", "name", "engine", "host", "port", "user", "environment"},
    },
    "policy": {
        "cls": Policy,
        "valid": "policy_valid",
        "invalid": "policy_invalid",
        "required": {"name"},
    },
    "history": {
        "cls": HistoryEntry,
        "valid": "history_valid",
        "invalid": "history_invalid",
        "required": {"ts", "connection_id", "environment", "text"},
    },
    "snapshot": {
        "cls": SchemaSnapshot,
        "valid": "snapshot_valid",
        "invalid": "snapshot_invalid",
        "required": {"engine", "database"},
    },
    "report": {
        "cls": StatementReport,
        "valid": "report_valid",
        "invalid": "report_invalid",
        "required": {"statement", "elapsed"},
    },
    "statement": {
        "cls": Statement,
        "valid": "statement_valid",
        "invalid": "statement_invalid",
        "required": {"text"},
    },
}


def _rejected(
    cls: Any, doc: dict[str, Any], accept: Callable[[str], bool], reason: str = ""
) -> bool:
    try:
        cls.from_dict(doc)
    except ContractError as exc:
        return accept(exc.path) and reason in exc.message
    except Exception:  # noqa: BLE001
        return False
    return False


def _run_kind(name: str, spec: dict[str, Any]) -> list[tuple[str, bool]]:
    cls = spec["cls"]
    cases: list[tuple[str, bool]] = []
    valid = sorted((HERE / spec["valid"]).glob("*.toml"))
    for path in valid:
        try:
            c = cls.from_dict(_load(path))
            ok = cls.from_dict(c.to_dict()) == c
        except ContractError:
            ok = False
        cases.append((f"{spec['valid']}/{path.name}", ok))

    for path in sorted((HERE / spec["invalid"]).glob("*.toml")):
        doc = _load(path)
        expect = doc["expect_path"]
        cases.append(
            (
                f"{spec['invalid']}/{path.name}",
                _rejected(cls, doc["data"], lambda p, e=expect: p == e),
            )
        )

    for path in valid:
        base = _load(path)
        tag = f"{name}:{path.name}"
        for keys in _paths(base):
            dotted = ".".join(keys)
            for bad in BAD_VALUES:
                original = _get(base, keys[:-1])[keys[-1]]
                if type(bad) is type(original) and bad != {"__x": 1}:
                    continue
                doc = copy.deepcopy(base)
                _get(doc, keys[:-1])[keys[-1]] = bad
                ok = _rejected(cls, doc, lambda p, d=dotted: p == d or p.startswith(d + "."))
                cases.append((f"mutate/{tag}:{dotted}={bad!r}", ok))
            if len(keys) == 1 and keys[0] in spec["required"]:
                doc = copy.deepcopy(base)
                del doc[keys[0]]
                cases.append(
                    (f"drop/{tag}:{dotted}", _rejected(cls, doc, lambda p, d=dotted: p == d))
                )
        tables = [k for k in _paths(base) if isinstance(_get(base, k[:-1])[k[-1]], dict)]
        for keys in [(), *tables]:
            for extra in ("typo", "password"):
                doc = copy.deepcopy(base)
                _get(doc, keys)[extra] = "x"
                expected = ".".join((*keys, extra))
                cases.append(
                    (
                        f"inject/{tag}:{expected}",
                        _rejected(
                            cls,
                            doc,
                            lambda p, e=expected: p == e,
                            "contraseñas" if extra == "password" else "",
                        ),
                    )
                )
    return cases


COLUMNS = (
    "id", "name", "password", "Total Ventas", "ñandú", "a.b", "col'quote", 'col"dq', "x" * 128,
    "日本語", "`tick`", "select", "_id", "a b",
)  # fmt: skip
BIG_STR = "x" * ((1 << 20) + 1)
BIG_BYTES = b"\x00" * ((1 << 20) + 1)


def _scalar(rng: random.Random) -> Any:
    kind = rng.randrange(8)
    if kind == 0:
        return None
    if kind == 1:
        return rng.random() < 0.5
    if kind == 2:
        return rng.choice((0, -1, 2**63 - 1, -(2**63), 2**64 - 1, rng.randint(-(10**9), 10**9)))
    if kind == 3:
        return rng.choice((0.0, -0.0, 1.5, 1e308, -1e-308, rng.uniform(-1e6, 1e6)))
    if kind == 4:
        return rng.choice(("", "a'b\"c", "línea\nsalto\t", "\x00nul", "😀", "$b64", "x" * 5000))
    if kind == 5:
        return bytes(rng.randrange(256) for _ in range(rng.randint(0, 64)))
    if kind == 6:
        return "x" * (1 << 20)
    return rng.randint(0, 100)


def _columns(rng: random.Random, lo: int, hi: int) -> list[str]:
    return rng.sample(COLUMNS, rng.randint(lo, hi))


def gen_change(rng: random.Random) -> RowChange:
    kind = rng.choice(list(EditKind))
    keyed = {c: rng.choice((1, "a", b"k", 2.5, True)) for c in _columns(rng, 1, 3)}
    values = {c: _scalar(rng) for c in _columns(rng, 1, 5)}
    if kind is EditKind.INSERT:
        return RowChange(kind, {}, values)
    if kind is EditKind.DELETE:
        return RowChange(kind, keyed, {})
    return RowChange(kind, keyed, values)


def gen_changeset(rng: random.Random) -> ChangeSet:
    database = rng.choice((None, "app", "Ventas 2024"))
    table = rng.choice(("users", "orders", "tabla con espacios", "ñ", "x" * 128, "s.t"))
    return ChangeSet(table, database, [gen_change(rng) for _ in range(rng.randint(1, 8))])


def _typed(node: Any) -> Any:
    """Forma comparable que distingue 1, 1.0, True y b'1' (== de Python los confunde)."""
    if isinstance(node, ChangeSet):
        return (node.table, node.database, tuple(_typed(c) for c in node.changes))
    if isinstance(node, RowChange):
        return (node.kind, _typed(dict(node.key)), _typed(dict(node.values)))
    if isinstance(node, dict):
        return tuple((k, _typed(v)) for k, v in node.items())
    return (type(node).__name__, repr(node))


def _edit_roundtrip(rng: random.Random) -> bool:
    cs = gen_changeset(rng)
    data = cs.to_dict()
    wire = json.loads(json.dumps(data))
    again = ChangeSet.from_dict(wire)
    return (
        _typed(again) == _typed(cs)
        and again.to_dict() == data
        and ChangeSet.from_dict(data) == cs
        and hash(again) == hash(cs)
    )


def _many(n: int) -> list[Any]:
    return [{"kind": "delete", "key": {"id": i}} for i in range(n)]


def _mutations(cs: ChangeSet) -> list[tuple[str, Any, str]]:
    """(nombre, documento mutado, ruta de error esperada) para un ChangeSet válido."""
    base = cs.to_dict()
    out: list[tuple[str, Any, str]] = []

    def at(name: str, path: str, edit: Callable[[dict[str, Any]], None]) -> None:
        doc = copy.deepcopy(base)
        edit(doc)
        out.append((name, doc, path))

    ch = lambda d: d["changes"][0]  # noqa: E731
    top = {
        "table_empty": ("table", ""), "table_nul": ("table", "a\x00b"),
        "table_long": ("table", "t" * 129), "table_int": ("table", 5),
        "database_empty": ("database", ""), "database_nul": ("database", "a\x00"),
        "database_long": ("database", "d" * 129), "database_list": ("database", ["x"]),
        "changes_empty": ("changes", []), "changes_none": ("changes", None),
        "changes_dict": ("changes", {"a": 1}), "changes_str": ("changes", "abc"),
        "changes_too_many": ("changes", _many(5001)),
    }  # fmt: skip
    for name, (key, bad) in top.items():
        at(name, key, lambda d, k=key, b=bad: d.__setitem__(k, b))
    at("top_unknown", "typo", lambda d: d.__setitem__("typo", 1))
    at("top_password", "password", lambda d: d.__setitem__("password", "x"))
    at("top_no_table", "table", lambda d: d.pop("table"))
    at("top_no_changes", "changes", lambda d: d.pop("changes"))
    at("change_not_table", "changes[0]", lambda d: d["changes"].__setitem__(0, 7))
    at("change_unknown", "changes[0].typo", lambda d: ch(d).__setitem__("typo", 1))
    at("change_password", "changes[0].password", lambda d: ch(d).__setitem__("password", 1))
    at("change_no_kind", "changes[0].kind", lambda d: ch(d).pop("kind"))
    at("kind_unknown", "changes[0].kind", lambda d: ch(d).__setitem__("kind", "upsert"))
    at("kind_int", "changes[0].kind", lambda d: ch(d).__setitem__("kind", 1))
    at("key_not_table", "changes[0].key", lambda d: ch(d).__setitem__("key", [1]))
    at("values_not_table", "changes[0].values", lambda d: ch(d).__setitem__("values", "x"))

    # Forma exacta del primer cambio para forzar cada regla de kind.
    def force(kind: str, key: dict[str, Any], values: dict[str, Any]) -> Callable[[dict], None]:
        def edit(d: dict[str, Any]) -> None:
            ch(d).update(kind=kind, key=key, values=values)

        return edit

    at("update_no_key", "changes[0].key", force("update", {}, {"a": 1}))
    at("update_no_values", "changes[0].values", force("update", {"id": 1}, {}))
    at("delete_no_key", "changes[0].key", force("delete", {}, {}))
    at("delete_values", "changes[0].values", force("delete", {"id": 1}, {"a": 1}))
    at("insert_key", "changes[0].key", force("insert", {"id": 1}, {"a": 1}))
    at("insert_no_values", "changes[0].values", force("insert", {}, {}))
    at("key_null", "changes[0].key.id", force("update", {"id": None}, {"a": 1}))
    bad_values: dict[str, Any] = {
        "nan": float("nan"), "inf": float("inf"), "ninf": float("-inf"),
        "int_big": 2**64, "int_small": -(2**63) - 1, "str_big": BIG_STR,
        "bytes_raw": b"raw", "list": [1], "set": {1}, "tuple": (1,), "complex": 1j,
        "b64_bad": {"$b64": "!!!"}, "b64_int": {"$b64": 5}, "b64_extra": {"$b64": "AA==", "x": 1},
        "b64_other": {"x": "AA=="}, "b64_empty_table": {}, "b64_big": {"$b64": "A" * 1_500_000},
        "surrogate": "\ud800", "dec": __import__("decimal").Decimal(1),
    }  # fmt: skip
    for name, bad in bad_values.items():
        if name == "bytes_raw":
            continue  # bytes crudos son un valor válido en memoria; solo viajan codificados
        at(
            f"value_{name}",
            "changes[0].values.a",
            force("update", {"id": 1}, {"a": bad}),
        )
    for name, col in {
        "col_empty": "", "col_nul": "a\x00", "col_long": "c" * 129, "col_newline": "a\nb",
        "col_escape": "a\x1b[0m", "col_del": "a\x7f",
    }.items():  # fmt: skip
        at(f"values_{name}", f"changes[0].values.{col}", force("update", {"id": 1}, {col: 1}))
        at(f"key_{name}", f"changes[0].key.{col}", force("delete", {col: 1}, {}))
    at(
        "too_many_columns",
        "changes[0].values",
        force("insert", {}, {f"c{i}": 1 for i in range(1025)}),
    )
    return out


def _edit_mutation_rejected(case: tuple[str, Any, str]) -> bool:
    _, doc, path = case
    try:
        ChangeSet.from_dict(doc)
    except ContractError as exc:
        return exc.path == path
    except Exception:  # noqa: BLE001
        return False
    return False


def _constructor_rejects(n: int) -> bool:
    one = RowChange(EditKind.DELETE, {"id": 1}, {})
    try:
        ChangeSet("t", None, [one] * n)
    except ContractError as exc:
        return exc.path == "changes"
    return False


def _edit_cases() -> list[tuple[str, bool]]:
    rng = random.Random(SEED)  # noqa: S311
    cases: list[tuple[str, bool]] = []
    for i in range(N_EDIT_ROUNDTRIP):
        try:
            ok = _edit_roundtrip(rng)
        except Exception:  # noqa: BLE001
            ok = False
        cases.append((f"edits_roundtrip/{i}", ok))
    cases.append(("edits_direct/over_limit", _constructor_rejects(MAX_CHANGES + 1)))
    count = 0
    while count < N_EDIT_MUTATIONS:
        pool = _mutations(gen_changeset(rng))
        for case in pool:
            cases.append((f"edits_mutate/{count}:{case[0]}", _edit_mutation_rejected(case)))
            count += 1
            if count >= N_EDIT_MUTATIONS:
                break
    return cases


def run() -> dict[str, Any]:
    cases: list[tuple[str, bool]] = []
    for name, spec in KINDS.items():
        cases.extend(_run_kind(name, spec))
    cases.extend(_edit_cases())

    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases) if cases else 0.0,
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"contracts evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())
