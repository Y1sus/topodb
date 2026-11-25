# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades de las pruebas de export: páginas sintéticas y relectura de los archivos.
from __future__ import annotations

import csv
import json
from pathlib import Path

from tdb_contracts import Column, QueryResult


def page(names, rows) -> QueryResult:
    return QueryResult(tuple(Column(n, "text") for n in names), tuple(tuple(r) for r in rows))


def read_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.reader(fh))


def read_ndjson(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").split("\n")
    assert lines[-1] == ""
    return [json.loads(x) for x in lines[:-1]]


def read_json(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))


def leftovers(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


class Boom(Exception):
    pass


def failing_pages(good: list[QueryResult], boom_after: int):
    for i, p in enumerate(good):
        if i == boom_after:
            raise Boom("falla a mitad")
        yield p
    raise Boom("falla al final")
