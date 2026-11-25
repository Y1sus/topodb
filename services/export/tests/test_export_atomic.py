# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de escritura atómica, cancelación, destino, permisos y progreso de export.
import os
import stat

import pytest
from export_support import Boom, failing_pages, leftovers, page, read_csv
from tdb_export import (
    ExportCancelled,
    ExportError,
    ExportExists,
    ExportReport,
    export_pages,
)

FMTS = ["csv", "json", "ndjson"]


def pages(n_pages=4, per=1500):
    return [page(["i"], [(p * per + k,) for k in range(per)]) for p in range(n_pages)]


@pytest.mark.parametrize("fmt", FMTS)
@pytest.mark.parametrize("boom_after", [0, 1, 3, 4])
def test_error_a_mitad_no_deja_archivo_ni_temporal(tmp_path, fmt, boom_after):
    with pytest.raises(Boom):
        export_pages(failing_pages(pages(), boom_after), tmp_path / f"o.{fmt}", fmt)
    assert leftovers(tmp_path) == []


def test_error_con_overwrite_conserva_el_archivo_previo(tmp_path):
    out = tmp_path / "o.csv"
    out.write_text("previo")
    with pytest.raises(Boom):
        export_pages(failing_pages(pages(), 2), out, "csv", overwrite=True)
    assert out.read_text() == "previo" and leftovers(tmp_path) == ["o.csv"]


def test_el_temporal_existe_durante_la_escritura_y_no_el_destino(tmp_path):
    seen = {}

    def gen():
        yield pages(1)[0]
        seen["files"] = leftovers(tmp_path)
        yield pages(1)[0]

    export_pages(gen(), tmp_path / "o.csv", "csv")
    assert len(seen["files"]) == 1 and seen["files"][0].startswith(".tdb-export-")
    assert leftovers(tmp_path) == ["o.csv"]


@pytest.mark.parametrize("fmt", FMTS)
def test_cancelacion_no_deja_archivo(tmp_path, fmt):
    calls = []

    def cancel():
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(ExportCancelled):
        export_pages(pages(), tmp_path / f"o.{fmt}", fmt, cancel=cancel)
    assert leftovers(tmp_path) == []
    assert issubclass(ExportCancelled, ExportError)


def test_cancelacion_se_consulta_cada_mil_filas_como_maximo(tmp_path):
    seen = []

    def on_progress(n):
        seen.append(n)

    def cancel():
        return bool(seen) and seen[-1] >= 3000

    with pytest.raises(ExportCancelled):
        export_pages(
            [page(["i"], [(k,) for k in range(10_000)])],
            tmp_path / "o.csv",
            "csv",
            cancel=cancel,
            on_progress=on_progress,
        )
    assert max(seen) <= 4000


def test_cancelacion_inmediata_y_al_final(tmp_path):
    with pytest.raises(ExportCancelled):
        export_pages(pages(), tmp_path / "o.csv", "csv", cancel=lambda: True)
    with pytest.raises(ExportCancelled):
        export_pages([], tmp_path / "o.csv", "csv", cancel=lambda: True)
    assert leftovers(tmp_path) == []


def test_cancel_falso_exporta(tmp_path):
    rep = export_pages(pages(), tmp_path / "o.csv", "csv", cancel=lambda: False)
    assert rep.rows == 6000


def test_destino_existente_sin_overwrite(tmp_path):
    out = tmp_path / "o.csv"
    out.write_text("previo")
    with pytest.raises(ExportExists):
        export_pages(pages(), out, "csv")
    assert out.read_text() == "previo" and leftovers(tmp_path) == ["o.csv"]


def test_destino_existente_con_overwrite(tmp_path):
    out = tmp_path / "o.csv"
    out.write_text("previo")
    rep = export_pages([page(["a"], [(1,)])], out, "csv", overwrite=True)
    assert read_csv(out) == [["a"], ["1"]] and rep.rows == 1
    assert leftovers(tmp_path) == ["o.csv"]


def test_destino_creado_durante_la_exportacion_no_se_pisa(tmp_path):
    out = tmp_path / "o.csv"

    def gen():
        yield pages(1)[0]
        out.write_text("ganó otro")

    with pytest.raises(ExportExists):
        export_pages(gen(), out, "csv")
    assert out.read_text() == "ganó otro" and leftovers(tmp_path) == ["o.csv"]


@pytest.mark.parametrize("overwrite", [False, True])
def test_destino_symlink_se_rechaza(tmp_path, overwrite):
    real = tmp_path / "real.csv"
    real.write_text("intacto")
    link = tmp_path / "link.csv"
    link.symlink_to(real)
    with pytest.raises(ExportError, match="simbólico"):
        export_pages(pages(), link, "csv", overwrite=overwrite)
    assert real.read_text() == "intacto" and link.is_symlink()
    assert leftovers(tmp_path) == ["link.csv", "real.csv"]


def test_symlink_roto_se_rechaza(tmp_path):
    link = tmp_path / "link.csv"
    link.symlink_to(tmp_path / "no_existe")
    with pytest.raises(ExportError, match="simbólico"):
        export_pages(pages(), link, "csv", overwrite=True)
    assert not (tmp_path / "no_existe").exists()


def test_destino_directorio(tmp_path):
    (tmp_path / "d").mkdir()
    with pytest.raises(ExportError, match="directorio"):
        export_pages(pages(), tmp_path / "d", "csv", overwrite=True)


def test_nombre_invalido(tmp_path):
    with pytest.raises(ExportError):
        export_pages(pages(), tmp_path / "x" / "..", "csv")


def test_permisos_del_archivo_0600(tmp_path):
    out = tmp_path / "o.csv"
    os.umask(0o000)
    try:
        export_pages(pages(1), out, "csv")
    finally:
        os.umask(0o022)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_overwrite_deja_0600(tmp_path):
    out = tmp_path / "o.csv"
    out.write_text("x")
    out.chmod(0o644)
    export_pages(pages(1), out, "csv", overwrite=True)
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_crea_directorios_faltantes_0700(tmp_path):
    out = tmp_path / "a" / "b" / "o.csv"
    os.umask(0o000)
    try:
        export_pages(pages(1), out, "csv")
    finally:
        os.umask(0o022)
    assert out.exists() and leftovers(out.parent) == ["o.csv"]
    assert stat.S_IMODE((tmp_path / "a").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "a" / "b").stat().st_mode) == 0o700


def test_no_cambia_permisos_del_directorio_existente(tmp_path):
    tmp_path.chmod(0o755)
    export_pages(pages(1), tmp_path / "o.csv", "csv")
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o755


def test_padre_es_un_archivo(tmp_path):
    (tmp_path / "f").write_text("x")
    with pytest.raises(ExportError):
        export_pages(pages(1), tmp_path / "f" / "o.csv", "csv")


def test_progreso(tmp_path):
    seen = []
    export_pages(pages(3, 2500), tmp_path / "o.csv", "csv", on_progress=seen.append)
    assert seen[-1] == 7500 and seen == sorted(seen)
    assert all(b - a <= 1000 for a, b in zip([0, *seen], seen, strict=False))
    assert len(seen) == len(set(seen))


def test_progreso_sin_filas(tmp_path):
    seen = []
    export_pages([page(["a"], [])], tmp_path / "o.csv", "csv", on_progress=seen.append)
    assert seen == [0]


def test_error_en_on_progress_limpia(tmp_path):
    def bad(_):
        raise Boom("x")

    with pytest.raises(Boom):
        export_pages(pages(), tmp_path / "o.csv", "csv", on_progress=bad)
    assert leftovers(tmp_path) == []


def test_reporte_con_reloj_inyectado(tmp_path):
    ticks = iter([10.0, 12.5])
    out = tmp_path / "o.csv"
    rep = export_pages([page(["a"], [(1,)])], out, "csv", clock=lambda: next(ticks))
    assert rep == ExportReport(path=out.resolve(), rows=1, bytes=6, seconds=2.5)


def test_cierra_el_iterador_de_paginas(tmp_path):
    closed = []

    def gen():
        try:
            yield from pages(3)
        finally:
            closed.append(1)

    with pytest.raises(ExportCancelled):
        export_pages(gen(), tmp_path / "o.csv", "csv", cancel=lambda: True)
    assert closed == [1]
