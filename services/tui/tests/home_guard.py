# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Guarda del HOME real: instantánea de solo lectura (existencia, tamaño, mtime) y su comparación.
from __future__ import annotations

from pathlib import Path

Snapshot = dict[str, tuple[int, int]]

WATCHED = (".local/state/tdb", ".local/share/tdb", ".config/tdb", "tdb-exports")
# Rutas donde un tdb real (el uso diario de Jesús) escribe a la vez: solo se vigila que no
# aparezcan ni desaparezcan archivos, no su contenido ni los auxiliares -wal/-shm.
PRESENCE_ONLY = (".local/share/tdb", ".local/state/tdb", ".config/tdb")
SQLITE_SIDECARS = ("-wal", "-shm", "-journal")


def snapshot(
    home: Path,
    watched: tuple[str, ...] = WATCHED,
    presence_only: tuple[str, ...] = PRESENCE_ONLY,
) -> Snapshot:
    """Ruta relativa -> (tamaño, mtime_ns) de cada archivo bajo las rutas vigiladas; solo lee."""
    out: Snapshot = {}
    for rel in watched:
        root = home / rel
        try:
            if not root.exists():
                continue
            paths = [root, *root.rglob("*")] if root.is_dir() else [root]
        except OSError:
            continue
        for path in paths:
            try:
                st = path.stat()
            except OSError:
                continue
            rel_path = str(path.relative_to(home))
            if rel in presence_only:
                if not path.name.endswith(SQLITE_SIDECARS):
                    out[rel_path] = (0, 0)
                continue
            out[rel_path] = (st.st_size, st.st_mtime_ns)
    return out


def diff(before: Snapshot, after: Snapshot) -> list[str]:
    """Descripción legible de lo que apareció, desapareció o cambió."""
    found = [f"apareció {k}" for k in sorted(after.keys() - before.keys())]
    found += [f"desapareció {k}" for k in sorted(before.keys() - after.keys())]
    found += [
        f"cambió {k}"
        for k in sorted(k for k in before.keys() & after.keys() if before[k] != after[k])
    ]
    return found
