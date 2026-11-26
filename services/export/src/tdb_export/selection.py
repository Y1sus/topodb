# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Serializa en memoria una selección de filas para el portapapeles.
from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

from tdb_export.errors import ExportError
from tdb_export.values import csv_cell
from tdb_export.writers import WRITERS

COPY_FORMATS = ("csv", "tsv", "json", "ndjson", "markdown")
_DELIMITERS = {"csv": ",", "tsv": "\t"}
_LINE_BREAK = re.compile("\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")


def _delimited(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    delimiter: str,
    headers: bool,
    null_text: str,
    guard: bool,
) -> str:
    lines: list[str] = []
    # Con "\r\n" el módulo csv entrecomilla tanto "\r" como "\n" en cualquier versión.
    writer = csv.writer(
        SimpleNamespace(write=lines.append), delimiter=delimiter, lineterminator="\r\n"
    )
    if headers:
        writer.writerow([csv_cell(c, guard) for c in columns])
    writer.writerows([null_text if v is None else csv_cell(v, guard) for v in row] for row in rows)
    return "\n".join(line.removesuffix("\r\n") for line in lines)


def _json(columns: Sequence[str], rows: Sequence[Sequence[Any]], fmt: str) -> str:
    buffer = io.StringIO()
    writer = WRITERS[fmt](buffer, columns, False)
    writer.write_rows(rows)
    writer.finish()
    return buffer.getvalue().removesuffix("\n")


def _markdown_text(text: str) -> str:
    return _LINE_BREAK.sub("<br>", text.replace("\\", "\\\\").replace("|", "\\|"))


def _markdown_line(cells: Sequence[str]) -> str:
    return f"| {' | '.join(cells)} |"


def _markdown(columns: Sequence[str], rows: Sequence[Sequence[Any]], null_text: str) -> str:
    null = _markdown_text(null_text or "NULL")
    lines = [
        _markdown_line([_markdown_text(csv_cell(c)) for c in columns]),
        _markdown_line(["---"] * len(columns)),
    ]
    lines += [
        _markdown_line([null if v is None else _markdown_text(csv_cell(v)) for v in row])
        for row in rows
    ]
    return "\n".join(lines)


def render_selection(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    fmt: str,
    *,
    headers: bool = True,
    null_text: str = "",
    guard: bool = False,
) -> str:
    """Texto de la selección en `fmt`, sin salto de línea final."""
    if fmt not in COPY_FORMATS:
        raise ExportError(f"formato desconocido: {fmt!r}")
    if not columns:
        raise ExportError("no hay columnas que copiar")
    for row in rows:
        if len(row) != len(columns):
            raise ExportError(f"fila con {len(row)} valores, se esperaban {len(columns)}")
    if fmt in _DELIMITERS:
        text = _delimited(columns, rows, _DELIMITERS[fmt], headers, null_text, guard)
    elif fmt == "markdown":
        text = _markdown(columns, rows, null_text)
    else:
        text = _json(columns, rows, fmt)
    # Igual que el archivo exportado: los surrogates sueltos salen como "?".
    return text.encode("utf-8", "replace").decode("utf-8")
