# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Resumen del reporte de importación (texto y JSON) sin hosts, usuarios, rutas ni secretos.
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from tdb_importer.model import ApplyReport, ImportReport

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _clean(text: str) -> str:
    return _CONTROL.sub("?", text)


def counts(report: ImportReport) -> dict[str, Any]:
    items = report.imported
    return {
        "total": len(items) + len(report.skipped),
        "imported": len(items),
        "skipped": len(report.skipped),
        "by_engine": dict(Counter(i.engine for i in items)),
        "by_group": dict(Counter(i.group or "(sin grupo)" for i in items)),
        "with_tunnel": sum(i.has_tunnel for i in items),
        "without_tunnel": sum(not i.has_tunnel for i in items),
        "remarks": report.remarks_count,
    }


def to_json(report: ImportReport, applied: ApplyReport | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "counts": counts(report),
        "connections": [
            {"name": i.name, "engine": i.engine, "group": i.group, "tunnel": i.has_tunnel}
            for i in report.imported
        ],
        "skipped": [{"name": s.name, "reason": s.reason} for s in report.skipped],
        "warnings": list(report.warnings),
        "applied": applied is not None,
    }
    if applied is not None:
        out["apply"] = {
            "written": list(applied.written),
            "backups": list(applied.backups),
            "added": len(applied.added),
            "duplicates": len(applied.duplicates),
            "environments_added": list(applied.environments_added),
            "warnings": list(applied.warnings),
        }
    return out


def _line(title: str, mapping: dict[str, int]) -> str:
    return f"{title}: " + (", ".join(f"{k} {v}" for k, v in sorted(mapping.items())) or "ninguno")


def to_text(report: ImportReport, applied: ApplyReport | None = None) -> str:
    c = counts(report)
    lines = [
        "Importación aplicada." if applied else "Ensayo en seco: no se escribió nada.",
        f"Conexiones: {c['imported']} importables de {c['total']}",
        _line("Por motor", c["by_engine"]),
        _line("Por grupo", c["by_group"]),
        f"Túnel: con {c['with_tunnel']}, sin {c['without_tunnel']}",
        f"Con notas (remarks, no importadas): {c['remarks']}",
    ]
    if applied:
        lines += [
            f"Escritos: {', '.join(applied.written) or 'nada'}",
            f"Respaldos: {', '.join(applied.backups) or 'ninguno'}",
            f"Agregadas: {len(applied.added)}, duplicadas omitidas: {len(applied.duplicates)}",
        ]
    if applied:
        lines += [f"AVISO: {w}" for w in applied.warnings]
    lines.append(f"Saltadas ({len(report.skipped)}):")
    lines += [f"  - {_clean(s.name)}: {_clean(s.reason)}" for s in report.skipped]
    lines.append(f"Advertencias ({len(report.warnings)}):")
    lines += [f"  - {_clean(w)}" for w in report.warnings]
    lines.append("Conexiones:")
    lines += [
        f"  - {_clean(i.name)} | {i.engine} | {_clean(i.group) or '(sin grupo)'} | "
        f"{'túnel' if i.has_tunnel else 'directa'}"
        for i in report.imported
    ]
    return "\n".join(lines)
