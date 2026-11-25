# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Añade al sys.path el src de contracts cuando el paquete no está instalado.
from __future__ import annotations

import sys
from pathlib import Path


def setup() -> None:
    sub = Path(__file__).resolve().parents[4] / "contracts" / "src"
    if sub.is_dir() and str(sub) not in sys.path:
        sys.path.append(str(sub))
