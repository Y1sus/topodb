# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Punto de entrada: python -m tdb_importer --idea-dir DIR [--apply].
from __future__ import annotations

from tdb_importer import _paths

_paths.setup()

from tdb_importer.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
