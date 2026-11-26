# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Las pruebas de tiempo miden con el montón congelado, para no contar la recolección de basura.
from __future__ import annotations

import gc
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def _montón_congelado_al_medir(request: pytest.FixtureRequest) -> Iterator[None]:
    """La puerta recoge todo el repo en un proceso (cientos de miles de objetos) y una recolección
    dura decenas de ms (47 a 63 con Python 3.14.4): se contaba como bloqueo de lo medido."""
    if request.node.get_closest_marker("timing") is None:
        yield
        return
    gc.collect()
    gc.freeze()
    try:
        yield
    finally:
        gc.unfreeze()
