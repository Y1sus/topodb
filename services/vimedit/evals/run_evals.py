# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval con oráculo real: compara el motor con `nvim --headless` en casos aleatorios (semilla fija).
# Uso: run_evals.py [--cases N] [--seed S] [--show K] [--write-corpus] [--workers W]
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

import gen  # noqa: E402
import oracle  # noqa: E402
from tdb_vimedit.notation import parse_keys  # noqa: E402
from tdb_vimedit.replay import REGISTERS, replay  # noqa: E402

THRESHOLD = 1.0
SEED = 20260401
CASES = 800
CORPUS_SIZE = 60
CORPUS_SEED = 4242
REGS = list(REGISTERS)
WORKDIR = Path(tempfile.gettempdir()) / "tdb_vimedit_oracle"

_MULTILINE_C = re.compile(r"^\d*c(G|gg|j|k|\+|-|_|\}|\{|ap|ip|\d*[jk])")
_UNDO = re.compile(r"^(\d*u|<C-r>)$")


def _multiline_change_undo(case: dict, want: dict, got: dict) -> bool:
    """Solo el cursor difiere y hay un `c` multilínea seguido de deshacer/rehacer."""
    if want["text"] != got["text"] or want["regs"] != got["regs"]:
        return False
    toks = case["tokens"]
    return any(_MULTILINE_C.match(t) for t in toks) and any(_UNDO.match(t) for t in toks)


def _visual_shift_dot(case: dict, want: dict, got: dict) -> bool:
    """Solo el cursor difiere al repetir con `.` un `>` o `<` hecho en Visual."""
    if want["text"] != got["text"] or want["regs"] != got["regs"]:
        return False
    toks = case["tokens"]
    visual = any(t in ("v", "V") for t in toks) and any(t in (">", "<") for t in toks)
    return visual and any(re.match(r"^\d*\.$", t) for t in toks)


# Divergencias conocidas: (nombre, razón, predicado sobre (caso, esperado, obtenido)).
KNOWN: list[tuple[str, str, object]] = [
    (
        "undo-cursor-c-multilinea",
        "vim guarda varias entradas de deshacer en un `c` multilínea y coloca el cursor según "
        "la primera; el motor guarda una sola entrada por comando",
        _multiline_change_undo,
    ),
    (
        "cursor-punto-shift-visual",
        "al repetir un `>`/`<` de Visual, nvim coloca la columna deseada anterior a Visual",
        _visual_shift_dot,
    ),
]


def play(case: dict) -> dict:
    out = replay(case["text"], tuple(case["cursor"]), case["tokens"])
    return {"text": out.text, "cursor": list(out.cursor), "mode": "n", "regs": out.regs}


def expected_of(res: dict) -> dict:
    regs = res.get("regs") or {}
    if isinstance(regs, list):
        regs = {}
    return {
        "text": res["text"],
        "cursor": res["cursor"],
        "mode": "n",
        "regs": {r: v for r, v in regs.items() if r in REGS},
    }


def oracle_tokens(case: dict) -> list[list[str]]:
    return [parse_keys(t) for t in case["tokens"]]


def run(cases: list[dict], workers: int) -> list[dict]:
    payload = [
        {"text": c["text"], "cursor": c["cursor"], "tokens": oracle_tokens(c)} for c in cases
    ]
    return oracle.run_many(payload, WORKDIR, workers)


def known_reason(case: dict, want: dict, got: dict) -> str | None:
    for name, reason, pred in KNOWN:
        if pred(case, want, got):  # type: ignore[operator]
            return f"{name}: {reason}"
    return None


def compare(cases: list[dict], results: list[dict]) -> tuple[list, list, int]:
    bad: list[tuple[dict, dict, dict]] = []
    known: list[tuple[dict, str]] = []
    skipped = 0
    for c, r in zip(cases, results, strict=True):
        if r.get("failed"):
            skipped += 1
            continue
        want = expected_of(r)
        try:
            got = play(c)
        except Exception as exc:  # noqa: BLE001
            got = {"text": f"EXCEPCION {exc!r}", "cursor": [-1, -1], "mode": "?", "regs": {}}
        if got == want:
            continue
        reason = known_reason(c, want, got)
        if reason:
            known.append((c, reason))
        else:
            bad.append((c, want, got))
    return bad, known, skipped


def still_bad(case: dict) -> bool:
    res = run([case], 1)[0]
    if res.get("failed"):
        return False
    try:
        return play(case) != expected_of(res)
    except Exception:  # noqa: BLE001
        return True


def minimize(case: dict) -> dict:
    """Quita tokens mientras el caso siga difiriendo; luego acorta el texto por líneas."""
    case = {**case, "tokens": list(case["tokens"])}
    i = 0
    while i < len(case["tokens"]):
        trial = {**case, "tokens": case["tokens"][:i] + case["tokens"][i + 1 :]}
        if trial["tokens"] and still_bad(trial):
            case = trial
        else:
            i += 1
    return case


def show(bad: list, k: int) -> None:
    for c, want, got in bad[:k]:
        print("-" * 70)
        print("tokens :", c["tokens"], "cursor0:", c["cursor"])
        print("texto0 :", json.dumps(c["text"]))
        for key in ("text", "cursor", "regs"):
            if want[key] != got[key]:
                print(
                    f"  {key}: nvim={json.dumps(want[key])}\n  {key}: motor={json.dumps(got[key])}"
                )


def write_corpus(path: Path, cases: list[dict], results: list[dict], size: int) -> int:
    """Escribe `size` casos repartidos de forma uniforme entre los que coinciden con nvim."""
    good = []
    for c, r in zip(cases, results, strict=True):
        if r.get("failed"):
            continue
        want = expected_of(r)
        if play(c) == want:
            good.append((c, want))
    step = max(1, len(good) // size)
    picked = good[::step][:size]
    out = [
        "# Autor: Jesús Montalvo | jmontalvo_m@outlook.com",
        "# Corpus fijo generado con nvim (run_evals.py --write-corpus). No editar a mano.",
        "",
    ]
    for c, want in picked:
        out.append("[[case]]")
        out.append(f"text = {json.dumps(c['text'])}")
        out.append(f"cursor = {json.dumps(c['cursor'])}")
        out.append(f"tokens = {json.dumps(c['tokens'])}")
        out.append(f"want_text = {json.dumps(want['text'])}")
        out.append(f"want_cursor = {json.dumps(want['cursor'])}")
        regs = ", ".join(
            f"{json.dumps(k)} = {json.dumps(v)}" for k, v in sorted(want["regs"].items())
        )
        out.append(f"want_regs = {{ {regs} }}")
        out.append("")
    path.write_text("\n".join(out), encoding="utf-8")
    return len(picked)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=CASES)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--min", action="store_true", help="minimiza los casos mostrados")
    ap.add_argument("--write-corpus", action="store_true")
    args = ap.parse_args()
    if args.write_corpus:
        args.seed, args.cases = CORPUS_SEED, 400
    cases = gen.make_cases(args.seed, args.cases)
    results = run(cases, args.workers)
    if args.write_corpus:
        n = write_corpus(HERE.parent / "tests" / "corpus.toml", cases, results, CORPUS_SIZE)
        print(f"corpus escrito: {n} casos")
        return 0
    bad, known, skipped = compare(cases, results)
    total = len(cases) - skipped
    rate = (total - len(bad)) / total if total else 0.0
    print(f"casos={total} coinciden={total - len(bad) - len(known)} conocidas={len(known)} "
          f"difieren={len(bad)} sin_oraculo={skipped} tasa={rate:.4f}")  # fmt: skip
    if args.min:
        bad = [(minimize(c), *(lambda m: (expected_of(run([m], 1)[0]), play(m)))(minimize(c)))
               for c, _w, _g in bad[: args.show]]  # fmt: skip
    show(bad, args.show)
    line = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "seed": args.seed,
        "cases": total,
        "diverge": len(bad),
        "known": len(known),
        "rate": round(rate, 4),
    }
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    return 0 if rate >= THRESHOLD else 1


if __name__ == "__main__":
    sys.exit(main())
