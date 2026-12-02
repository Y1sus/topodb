# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Punto de entrada: python -m tdb_history [--apply] [--path ARCHIVO]. Solo imprime conteos.
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from tdb_history import _paths

_paths.setup()

from tdb_history.errors import HistoryError  # noqa: E402
from tdb_history.reredact import TIMEOUT, Report, reredact  # noqa: E402

OK, INCOMPLETE, FAILED = 0, 1, 2


def _lines(report: Report) -> list[str]:
    if not report.exists:
        out = [f"No hay historial en {report.path}"]
    else:
        out = [
            f"Historial: {report.path}",
            f"Entradas: {report.total}",
            f"{'Redactadas' if report.applied else 'Por redactar'}: {report.changed} "
            f"(sentencia: {report.text_changes}, error: {report.error_changes})",
        ]
        if not report.applied:
            out.append("No se modificó nada. Con tdb cerrado, repite con --apply.")
        elif report.purged:
            out.append("Índice de búsqueda reconstruido y WAL vaciado.")
        else:
            out.append(
                "INCOMPLETO: otro proceso tiene el historial abierto y pueden quedar restos en "
                "disco. Cierra tdb y repite con --apply."
            )
    if report.quarantined:
        out.append("Archivos apartados por corrupción, sin revisar ni borrar:")
        out += [f"  {name}" for name in report.quarantined]
    return out


def main(argv: Sequence[str] | None = None, *, timeout: float = TIMEOUT) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tdb_history",
        description="Vuelve a redactar las contraseñas del historial ya guardado.",
    )
    parser.add_argument("--apply", action="store_true", help="escribe los cambios (sin copia)")
    parser.add_argument("--path", type=Path, help="archivo del historial (por defecto, el de tdb)")
    args = parser.parse_args(argv)
    try:
        report = reredact(args.path, apply=args.apply, timeout=timeout)
    except HistoryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return FAILED
    print("\n".join(_lines(report)))
    return INCOMPLETE if report.applied and not report.purged else OK


if __name__ == "__main__":
    raise SystemExit(main())
