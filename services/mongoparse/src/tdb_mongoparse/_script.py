# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# parse_script: separa un script mongosh en sentencias y arma los Statement del contrato.
from __future__ import annotations

from tdb_contracts import Risk, Statement, StatementKind

from tdb_mongoparse._classify import classify, implied_risks
from tdb_mongoparse._scan import split_script

_ORDER = tuple(Risk)


def _unclassified(text: str) -> Statement:
    risks = implied_risks(text) | {Risk.UNCLASSIFIED}
    return Statement(
        text, StatementKind.OTHER, 0, len(text), (), tuple(r for r in _ORDER if r in risks)
    )


def _statement(text: str, start: int, end: int) -> Statement:
    seg = text[start:end]
    try:
        res = classify(seg)
    except Exception:
        res = None
    if res is None:
        base = _unclassified(seg)
        return Statement(seg, base.kind, start, end, (), base.risks)
    risks = tuple(r for r in _ORDER if r in res.risks)
    return Statement(seg, res.kind, start, end, res.tables, risks)


def parse_script(text: str) -> tuple[Statement, ...]:
    """Sentencias del script con kind, riesgos y colecciones. Solo lanza TypeError si no es str."""
    if not isinstance(text, str):
        raise TypeError("text debe ser str")
    try:
        ranges = split_script(text)
    except Exception:
        stripped = text.strip()
        if not stripped:
            return ()
        start = text.index(stripped[0])
        return (_statement_fail(text, start, start + len(stripped)),)
    return tuple(_statement(text, s, e) for s, e in ranges)


def _statement_fail(text: str, start: int, end: int) -> Statement:
    seg = text[start:end]
    base = _unclassified(seg)
    return Statement(seg, base.kind, start, end, (), base.risks)
