# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Redacción y recorte de texto (stderr de ssh) antes de mostrarlo.
from __future__ import annotations

from collections.abc import Iterable

MAX_LEN = 500


def redact(text: str, secrets: Iterable[str | None] = (), limit: int = MAX_LEN) -> str:
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        text = text.replace(secret, "***")
    text = "".join(ch if ch.isprintable() or ch in "\n\t" else "?" for ch in text).strip()
    return text if len(text) <= limit else "..." + text[-limit:]
