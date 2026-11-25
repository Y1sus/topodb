# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Rutas de salida sin colisión y escritura atómica de texto (0600) para exportaciones de la tui.
from __future__ import annotations

import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

SLUG_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def slug(name: str, fallback: str = "resultado") -> str:
    text = SLUG_RE.sub("-", name).strip("-.")
    return text[:60] or fallback


def stamp(now: datetime | None = None) -> str:
    return (now or datetime.now()).strftime("%Y%m%d-%H%M%S")  # noqa: DTZ005


def default_name(conn_id: str, fmt: str, now: datetime | None = None) -> str:
    return f"{slug(conn_id)}-{stamp(now)}.{fmt}"


def unique_path(directory: Path, stem: str, ext: str) -> Path:
    """`<stem>.<ext>` o `<stem>-N.<ext>` si ya existe; no crea nada."""
    for n in range(1000):
        candidate = directory / (f"{stem}.{ext}" if n == 0 else f"{stem}-{n}.{ext}")
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
    raise OSError("demasiados archivos con el mismo nombre")


def write_text_unique(directory: Path, stem: str, ext: str, text: str) -> Path:
    """Escribe texto en un archivo nuevo (0600) sin sobrescribir ni seguir enlaces."""
    directory.mkdir(parents=True, exist_ok=True)
    base = directory.resolve(strict=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tdb-text-", dir=base)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        for n in range(1000):
            final = base / (f"{stem}.{ext}" if n == 0 else f"{stem}-{n}.{ext}")
            try:
                os.link(tmp, final)
            except FileExistsError:
                continue
            return final
        raise OSError("demasiados archivos con el mismo nombre")
    finally:
        tmp.unlink(missing_ok=True)


def write_atomic(path: Path, text: str, mode: int = 0o600) -> None:
    """Escribe `path` por reemplazo atómico (archivo temporal vecino + `os.replace`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        tmp.chmod(mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
