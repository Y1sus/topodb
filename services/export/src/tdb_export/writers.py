# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Escritores en streaming por formato (csv, json, ndjson): reciben trozos de filas.
from __future__ import annotations

import csv
from collections.abc import Sequence
from typing import Any, TextIO

from tdb_export.errors import ExportError
from tdb_export.values import csv_cell, dumps, dumps_object, to_jsonable, unique_names


class _Base:
    def __init__(self, fh: TextIO, columns: Sequence[str], guard: bool) -> None:
        self.fh = fh
        self.names = list(columns)
        self.n = len(columns)
        self.guard = guard

    def _check(self, row: Sequence[Any]) -> None:
        if len(row) != self.n:
            raise ExportError(f"fila con {len(row)} valores, se esperaban {self.n}")

    def set_columns(self, columns: Sequence[str]) -> None:
        """Columnas de la página siguiente; por defecto deben coincidir con las ya fijadas."""
        if list(columns) != self.names:
            raise ExportError(_new_columns(self.names, columns))

    def finish(self) -> None:
        pass


def _new_columns(old: Sequence[str], new: Sequence[str]) -> str:
    extra = [c for c in new if c not in old]
    if extra and list(new[: len(old)]) == list(old):
        return (
            f"aparecieron columnas nuevas a mitad del resultado: {extra}; "
            "exporta como NDJSON o JSON"
        )
    return "las columnas cambiaron a mitad del resultado; exporta como NDJSON o JSON"


class CsvWriter(_Base):
    def __init__(self, fh: TextIO, columns: Sequence[str], guard: bool) -> None:
        super().__init__(fh, columns, guard)
        self.w = csv.writer(fh, lineterminator="\r\n")
        if columns:
            self.w.writerow([csv_cell(c, guard) for c in columns])

    def write_rows(self, rows: Sequence[Sequence[Any]]) -> None:
        guard, n = self.guard, self.n
        out = []
        for row in rows:
            if len(row) != n:
                self._check(row)
            out.append([csv_cell(v, guard) for v in row])
        self.w.writerows(out)


class _JsonObjects(_Base):
    def __init__(self, fh: TextIO, columns: Sequence[str], guard: bool) -> None:
        super().__init__(fh, columns, guard)
        self.keys = unique_names(list(columns))

    def set_columns(self, columns: Sequence[str]) -> None:
        if list(columns) != self.names:
            self.names = list(columns)
            self.n = len(self.names)
            self.keys = unique_names(self.names)

    def _objects(self, rows: Sequence[Sequence[Any]]) -> list[str]:
        keys, n = self.keys, self.n
        out = []
        for row in rows:
            if len(row) != n:
                self._check(row)
            obj = dict(zip(keys, map(to_jsonable, row), strict=True))
            try:
                out.append(dumps(obj))
            except TypeError:  # solo lo provoca un RawJson
                out.append(dumps_object(obj))
        return out


class JsonWriter(_JsonObjects):
    def __init__(self, fh: TextIO, columns: Sequence[str], guard: bool) -> None:
        super().__init__(fh, columns, guard)
        self.first = True

    def write_rows(self, rows: Sequence[Sequence[Any]]) -> None:
        objs = self._objects(rows)
        if not objs:
            return
        head = "[\n  " if self.first else ",\n  "
        self.first = False
        self.fh.write(head + ",\n  ".join(objs))

    def finish(self) -> None:
        self.fh.write("[]\n" if self.first else "\n]\n")


class NdjsonWriter(_JsonObjects):
    def write_rows(self, rows: Sequence[Sequence[Any]]) -> None:
        objs = self._objects(rows)
        if objs:
            self.fh.write("\n".join(objs) + "\n")


WRITERS = {"csv": CsvWriter, "json": JsonWriter, "ndjson": NdjsonWriter}
