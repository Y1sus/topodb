# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Generador puro de esperas con backoff exponencial y jitter.
from __future__ import annotations

import random
from collections.abc import Iterator


def backoff(
    base: float = 1.0,
    factor: float = 2.0,
    cap: float = 30.0,
    jitter: float = 0.25,
    rng: random.Random | None = None,
) -> Iterator[float]:
    """Cada espera = min(cap, base*factor^n) con ±jitter relativo; nunca supera cap ni baja de 0."""
    if base <= 0 or factor < 1 or cap <= 0 or not 0 <= jitter < 1:
        raise ValueError("parámetros de backoff inválidos")
    rng = rng or random.Random()  # noqa: S311
    delay = base
    while True:
        raw = min(cap, delay)
        yield min(cap, max(0.0, raw * (1 + rng.uniform(-jitter, jitter))))
        delay = min(cap, delay * factor)
