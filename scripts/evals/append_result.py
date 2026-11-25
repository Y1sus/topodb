# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Agrega a results.jsonl una línea por corrida de evals a partir del reporte del plugin.
import json
import sys
from datetime import UTC, datetime
from pathlib import Path


def merge(reports: list[dict]) -> dict:
    out: dict = {"cases": 0, "passed": 0, "failed": 0, "skipped": 0, "duration_s": 0.0, "evals": {}}
    for rep in reports:
        for key in ("cases", "passed", "failed", "skipped"):
            out[key] += rep.get(key, 0)
        out["duration_s"] = round(out["duration_s"] + rep.get("duration_s", 0.0), 1)
        out["evals"].update(rep.get("evals", {}))
    return out


def build_line(report_path: Path, rc: int) -> dict:
    parts: list[dict] = []
    for one in str(report_path).split(":"):
        try:
            parts.append(json.loads(Path(one).read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    report = merge(parts) if parts else {"error": "pytest no produjo reporte"}
    return {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "rc": rc,
        "ok": rc == 0 and report.get("failed", 1) == 0 and report.get("passed", 0) > 0,
        **report,
    }


def main(argv: list[str]) -> int:
    report, results, rc = Path(argv[1]), Path(argv[2]), int(argv[3])
    line = build_line(report, rc)
    with results.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
