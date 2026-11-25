# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Redacción y búsqueda de secretos en texto, reutilizable por history y logs.
from __future__ import annotations

from collections.abc import Iterable

MASK = "***"


def _spans(text: str, secrets: Iterable[str]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for secret in {s for s in secrets if s}:
        start = text.find(secret)
        while start != -1:
            spans.append((start, start + len(secret)))
            start = text.find(secret, start + 1)
    return spans


def find_secrets_in_text(text: str, secrets: Iterable[str]) -> list[int]:
    """Offsets de inicio de cada aparición (incluye solapadas), ordenados y sin repetir."""
    return sorted({start for start, _ in _spans(text, secrets)})


def redact(text: str, secrets: Iterable[str]) -> str:
    """Reemplaza cada secreto por `***`; los solapados se funden en un solo bloque."""
    merged: list[list[int]] = []
    for start, end in sorted(_spans(text, secrets)):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out: list[str] = []
    pos = 0
    for start, end in merged:
        out.append(text[pos:start])
        out.append(MASK)
        pos = end
    out.append(text[pos:])
    return "".join(out)
