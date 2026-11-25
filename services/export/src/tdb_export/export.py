# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Exporta páginas de un resultado a archivo en streaming con escritura atómica.
from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING

from tdb_export.errors import ExportCancelled, ExportError, ExportExists
from tdb_export.writers import WRITERS

if TYPE_CHECKING:
    from tdb_contracts import QueryResult

FORMATS = ("csv", "json", "ndjson")
CHUNK = 1000


@dataclass(frozen=True)
class ExportReport:
    path: Path
    rows: int
    bytes: int
    seconds: float


def _prepare_target(path: Path, overwrite: bool) -> Path:
    name = path.name
    if name in ("", ".", ".."):
        raise ExportError(f"ruta de destino no válida: {path}")
    parent = path.parent
    try:
        missing = []
        anc = parent
        while not anc.exists():
            missing.append(anc)
            anc = anc.parent
        for d in reversed(missing):
            os.mkdir(d, 0o700)
        if not parent.is_dir():
            raise ExportError(f"el directorio de destino no es un directorio: {parent}")
        final = parent.resolve(strict=True) / name
        if os.path.islink(final):
            raise ExportError(f"el destino es un enlace simbólico: {final}")
        if final.is_dir():
            raise ExportError(f"el destino es un directorio: {final}")
        if os.path.lexists(final) and not overwrite:
            raise ExportExists(str(final))
    except OSError as exc:
        raise ExportError(f"no se pudo preparar {path}: {exc.strerror or exc}") from exc
    return final


def _commit(tmp: str, final: Path, overwrite: bool) -> None:
    try:
        if os.path.islink(final):
            raise ExportError(f"el destino es un enlace simbólico: {final}")
        if overwrite:
            os.replace(tmp, final)
            return
        try:
            os.link(tmp, final)
        except FileExistsError as exc:
            raise ExportExists(str(final)) from exc
        except (PermissionError, NotImplementedError):
            if os.path.lexists(final):
                raise ExportExists(str(final)) from None
            os.replace(tmp, final)
            return
        os.unlink(tmp)
    except OSError as exc:
        raise ExportError(f"no se pudo escribir {final}: {exc.strerror or exc}") from exc


def _stream(fh, pages, fmt, guard, cancel, on_progress) -> int:
    writer = None
    names: list[str] = []
    rows = 0
    reported = -1
    for page in pages:
        if cancel is not None and cancel():
            raise ExportCancelled("exportación cancelada")
        now = [c.name for c in page.columns]
        if writer is None:
            writer = WRITERS[fmt](fh, now, guard)
            names = now
        elif now != names:
            writer.set_columns(now)
            names = now
        for chunk in batched(page.rows, CHUNK):
            if cancel is not None and cancel():
                raise ExportCancelled("exportación cancelada")
            writer.write_rows(chunk)
            rows += len(chunk)
            if on_progress is not None:
                on_progress(rows)
                reported = rows
    if writer is None:
        writer = WRITERS[fmt](fh, [], guard)
    writer.finish()
    if on_progress is not None and reported != rows:
        on_progress(rows)
    return rows


def export_pages(
    pages: Iterable[QueryResult],
    path: Path,
    fmt: str,
    *,
    overwrite: bool = False,
    cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[int], None] | None = None,
    formula_guard: bool = False,
    clock=time.monotonic,
) -> ExportReport:
    if fmt not in FORMATS:
        raise ExportError(f"formato desconocido: {fmt!r}")
    started = clock()
    final = _prepare_target(Path(path), overwrite)
    try:
        fd, tmp = tempfile.mkstemp(prefix=".tdb-export-", suffix=".tmp", dir=final.parent)
    except OSError as exc:
        raise ExportError(f"no se pudo crear el temporal: {exc.strerror or exc}") from exc
    it = iter(pages)
    try:
        with open(fd, "w", encoding="utf-8", errors="replace", newline="") as fh:
            rows = _stream(fh, it, fmt, formula_guard, cancel, on_progress)
            fh.flush()
            os.fsync(fh.fileno())
            size = os.fstat(fh.fileno()).st_size
        if cancel is not None and cancel():
            raise ExportCancelled("exportación cancelada")
        _commit(tmp, final, overwrite)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    finally:
        close = getattr(it, "close", None)
        if close is not None:
            close()
    return ExportReport(path=final, rows=rows, bytes=size, seconds=clock() - started)
