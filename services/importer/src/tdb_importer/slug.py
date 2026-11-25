# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Slugs de ids y ambientes a partir de nombres arbitrarios de DataGrip.
from __future__ import annotations

import re
import unicodedata

MAX_SLUG = 64
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def slugify(text: str, fallback: str = "conexion") -> str:
    """Minúsculas, sin acentos, no [a-z0-9] -> '-', colapsado y recortado a 64."""
    base = unicodedata.normalize("NFKD", text)
    base = "".join(c for c in base if not unicodedata.combining(c)).lower()
    slug = _NON_ALNUM.sub("-", base).strip("-")[:MAX_SLUG].strip("-")
    return slug or fallback


def unique_slug(base: str, used: set[str]) -> str:
    """Devuelve base o base-2, base-3... sin exceder 64 caracteres; lo registra en used."""
    cand = base
    n = 1
    while cand in used:
        n += 1
        suffix = f"-{n}"
        cand = base[: MAX_SLUG - len(suffix)].rstrip("-") + suffix
    used.add(cand)
    return cand
