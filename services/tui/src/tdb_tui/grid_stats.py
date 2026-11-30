# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Suma, promedio, mínimo y máximo de las celdas numéricas seleccionadas.
"""Puro. Suman enteros y decimales sin perder precisión; con algún flotante, la suma es flotante.
NULL, booleanos y texto (aunque parezca número) no cuentan; un JSON que es solo un número, sí."""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Any

from tdb_contracts import JsonText

from tdb_tui.model import json_number

SHOWN_DECIMALS = 6
PRECISION = 80


@dataclass(frozen=True)
class Stats:
    count: int
    total: int | float | Decimal
    mean: float | Decimal
    low: int | float | Decimal
    high: int | float | Decimal


def numbers(values: Iterable[Any]) -> list[Any]:
    plain = (json_number(v) if isinstance(v, JsonText) else v for v in values)
    return [
        v
        for v in plain
        if isinstance(v, (int, float, Decimal))
        and not isinstance(v, bool)
        and (isinstance(v, int) or math.isfinite(v))
    ]


def stats_of(values: Iterable[Any]) -> Stats | None:
    found = numbers(values)
    if not found:
        return None
    n = len(found)
    if any(isinstance(v, float) for v in found):
        total = math.fsum(float(v) for v in found)
        return Stats(n, total, total / n, min(found), max(found))
    with localcontext() as ctx:
        ctx.prec = PRECISION
        exact = sum(found, Decimal(0)) if any(isinstance(v, Decimal) for v in found) else sum(found)
        mean = Decimal(exact) / n
    return Stats(n, exact, mean, min(found), max(found))


def number_text(value: int | float | Decimal) -> str:
    """Texto corto: sin notación científica y con 6 decimales como mucho."""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else f"{value:.10g}"
    text = f"{value:f}"
    if "." not in text:
        return text
    whole, _, tail = text.partition(".")
    if len(tail) > SHOWN_DECIMALS:
        with localcontext() as ctx:
            ctx.prec = max(PRECISION, value.adjusted() + SHOWN_DECIMALS + 2)
            text = f"{value.quantize(Decimal(1).scaleb(-SHOWN_DECIMALS)):f}"
        whole, _, tail = text.partition(".")
    tail = tail.rstrip("0")
    return f"{whole}.{tail}" if tail else whole


def plain_number(value: int | float | Decimal) -> str:
    """El número completo, para pegar en otro sitio."""
    if isinstance(value, Decimal):
        return f"{value:f}"
    return repr(value) if isinstance(value, float) else str(value)


def stats_text(stats: Stats) -> str:
    return (
        f"suma {number_text(stats.total)} · prom {number_text(stats.mean)} · "
        f"mín {number_text(stats.low)} · máx {number_text(stats.high)}"
    )
