# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Prueba de memoria acotada: el pico no crece con el número de filas exportadas.
import gc
import tracemalloc

import pytest
from tdb_contracts import Column, QueryResult
from tdb_export import export_pages

COLS = (Column("id", "int"), Column("txt", "text"), Column("v", "float"))
PAGE = 1000
LIMIT_BYTES = 3 * 1024 * 1024


def gen(total_rows):
    for start in range(0, total_rows, PAGE):
        rows = tuple(
            (i, f'fila {i} con texto, y "comillas"', i * 0.5) for i in range(start, start + PAGE)
        )
        yield QueryResult(COLS, rows)


def peak(tmp_path, total, fmt):
    gc.collect()
    tracemalloc.start()
    try:
        export_pages(gen(total), tmp_path / f"o_{total}.{fmt}", fmt)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_pico_no_crece_con_las_filas_csv(tmp_path):
    small, big = peak(tmp_path, 10_000, "csv"), peak(tmp_path, 100_000, "csv")
    assert big < LIMIT_BYTES, f"pico {big} B con 100 000 filas"
    assert big < small * 1.5 + 256 * 1024, (small, big)


@pytest.mark.parametrize("fmt", ["json", "ndjson"])
def test_pico_acotado_json_y_ndjson(tmp_path, fmt):
    assert peak(tmp_path, 50_000, fmt) < LIMIT_BYTES
