# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de Session.export: barreras, formatos, cancelación, errores, progreso e historial.
# ruff: noqa: S105, S106
import csv
import json
import threading
from dataclasses import replace

import pytest
from phase5_fakes import Recorder, Rig5
from session_fakes import PASSWORD, POLICY_OPEN, POLICY_STRICT
from tdb_contracts import Action, Risk
from tdb_driver import ConnectionLost
from tdb_session import (
    Confirmation,
    ExportFinished,
    ExportFormat,
    ExportProgress,
    PlanRejected,
    RunStatus,
    Scope,
    SessionBusy,
    SessionClosed,
    SessionState,
)

ROWS = [[str(i), f"v{i}"] for i in range(5)]


def make(policy=POLICY_OPEN, recorder=None, fetch_size=1000, **driver_kwargs):
    rig = Rig5(driver_kwargs=driver_kwargs)
    return rig, rig.open(policy=policy, recorder=recorder, fetch_size=fetch_size)


def finish(handle):
    result = handle.wait(2)
    assert result is not None, "el export no terminó"
    return result


def only_files(path):
    return sorted(p.name for p in path.iterdir())


@pytest.mark.parametrize("fmt", list(ExportFormat))
def test_exporta_cada_formato_y_el_archivo_es_legible(tmp_path, fmt):
    rig, s = make(fetch_size=2)
    plan = s.plan("SELECT * FROM t", Scope.ALL)
    target = tmp_path / f"out.{fmt.value}"
    done = finish(s.export(plan, path=target, fmt=fmt))
    assert done.status is RunStatus.COMPLETED and s.state is SessionState.READY
    text = target.read_text(encoding="utf-8")
    if fmt is ExportFormat.CSV:
        assert list(csv.reader(text.splitlines())) == [["n", "s"], *ROWS]
    elif fmt is ExportFormat.JSON:
        assert json.loads(text) == [{"n": i, "s": f"v{i}"} for i in range(5)]
    else:
        assert [json.loads(line) for line in text.splitlines()] == [
            {"n": i, "s": f"v{i}"} for i in range(5)
        ]
    fin = rig.of(ExportFinished)
    assert len(fin) == 1 and fin[0].error is None and fin[0].rows == 5
    assert fin[0].path == str(target) and fin[0].bytes == target.stat().st_size
    assert fin[0].seconds >= 0 and fin[0].run_id == done.run_id
    assert only_files(tmp_path) == [target.name]
    assert rig.driver.executed == ["SELECT * FROM t"] and rig.driver.cursors[-1].closed


def test_fmt_como_texto_y_progreso_por_pagina(tmp_path):
    rig, s = make(fetch_size=2)
    plan = s.plan("SELECT 1", Scope.ALL)
    done = finish(s.export(plan, path=tmp_path / "a.csv", fmt="csv"))
    assert [e.rows for e in rig.of(ExportProgress)] == [2, 4, 5]
    kinds = [type(e).__name__ for e in rig.events]
    assert kinds[-3:] == ["ExportFinished", "StateChanged", "RunFinished"]
    assert done.reports[0].rows_affected == 5


def test_formato_invalido_lanza_value_error(tmp_path):
    rig, s = make()
    with pytest.raises(ValueError):
        s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "a", fmt="xlsx")


def test_barrera_plan_ajeno_viejo_y_falsificado(tmp_path):
    rig, s = make()
    old = s.plan("SELECT 1", Scope.ALL)
    s.plan("SELECT 2", Scope.ALL)
    with pytest.raises(PlanRejected):
        s.export(old, path=tmp_path / "a.csv", fmt=ExportFormat.CSV)
    _, other = make()
    with pytest.raises(PlanRejected):
        s.export(other.plan("SELECT 3", Scope.ALL), path=tmp_path / "a.csv", fmt=ExportFormat.CSV)
    assert rig.driver.executed == [] and only_files(tmp_path) == []


def test_barrera_plan_bloqueado_y_vacio(tmp_path):
    rig, s = make(POLICY_STRICT)
    for script in ("DROP TABLE x", ""):
        with pytest.raises(PlanRejected):
            s.export(s.plan(script, Scope.ALL), path=tmp_path / "a.csv", fmt=ExportFormat.CSV)
    assert rig.driver.executed == [] and only_files(tmp_path) == []


def test_plan_bloqueado_sigue_rechazado_aunque_la_politica_se_relaje(tmp_path):
    rig, s = make()
    s.policy = replace(POLICY_OPEN, rules=((Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.BLOCK),))
    plan = s.plan("SELECT * FROM t", Scope.ALL)
    assert plan.blocked
    s.policy = POLICY_OPEN
    with pytest.raises(PlanRejected, match="bloqueado"):
        s.export(plan, Confirmation(plan.plan_id, "develop"), path=tmp_path / "a.csv", fmt="csv")
    assert rig.driver.executed == [] and only_files(tmp_path) == []


def test_barrera_confirmacion_faltante_e_inexacta(tmp_path):
    rig, s = make(POLICY_STRICT)
    plan = s.plan("DELETE FROM t", Scope.ALL)
    with pytest.raises(PlanRejected):
        s.export(plan, path=tmp_path / "a.csv", fmt=ExportFormat.CSV)
    with pytest.raises(PlanRejected):
        s.export(plan, Confirmation(plan.plan_id + 1, "x"), path=tmp_path / "a.csv", fmt="csv")
    with pytest.raises(PlanRejected):
        s.export(plan, Confirmation(plan.plan_id, "DEVELOP"), path=tmp_path / "a.csv", fmt="csv")
    assert rig.driver.executed == []


def test_barrera_reevaluacion_del_guard(tmp_path):
    rig, s = make()
    plan = s.plan("SELECT * FROM t", Scope.ALL)
    assert plan.action is Action.ALLOW
    s.policy = replace(POLICY_OPEN, rules=((Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.CONFIRM),))
    with pytest.raises(PlanRejected, match="política cambió"):
        s.export(plan, Confirmation(plan.plan_id), path=tmp_path / "a.csv", fmt="csv")
    s.policy = replace(POLICY_OPEN, rules=((Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.BLOCK),))
    with pytest.raises(PlanRejected, match="bloquea"):
        s.export(plan, path=tmp_path / "a.csv", fmt="csv")
    assert rig.driver.executed == [] and only_files(tmp_path) == []


@pytest.mark.parametrize(
    "script", ["SELECT 1; SELECT 2", "UPDATE t SET a=1 WHERE id=1", "INSERT INTO t VALUES (1)"]
)
def test_barrera_exactamente_una_sentencia_con_resultado(tmp_path, script):
    rig, s = make()
    with pytest.raises(PlanRejected, match="exactamente una sentencia"):
        s.export(s.plan(script, Scope.ALL), path=tmp_path / "a.csv", fmt="csv")
    assert rig.driver.executed == [] and s.state is SessionState.READY


def test_confirmado_puede_exportar_y_deja_confirmed_en_el_historial(tmp_path):
    rec = Recorder()
    rig, s = make(recorder=rec)
    s.policy = replace(POLICY_OPEN, rules=((Risk.SELECT_WITHOUT_WHERE_OR_LIMIT, Action.CONFIRM),))
    plan = s.plan("SELECT * FROM t", Scope.ALL)
    assert plan.action is Action.CONFIRM
    with pytest.raises(PlanRejected):
        s.export(plan, path=tmp_path / "a.csv", fmt="csv")
    done = finish(s.export(plan, Confirmation(plan.plan_id), path=tmp_path / "a.csv", fmt="csv"))
    assert done.status is RunStatus.COMPLETED
    assert [(e.confirmed, e.action) for e in rec.entries] == [(True, Action.CONFIRM)]


def test_export_sin_confirmacion_requerida_deja_confirmed_falso(tmp_path):
    rec = Recorder()
    rig, s = make(POLICY_STRICT, rec)
    finish(s.export(s.plan("SELECT * FROM t", Scope.ALL), path=tmp_path / "a.csv", fmt="csv"))
    assert [e.confirmed for e in rec.entries] == [False]


def test_estados_cerrado_ocupado_y_perdido(tmp_path):
    release = threading.Event()
    rig, s = make(fetch_hook=lambda n: release.wait(2))
    plan = s.plan("SELECT 1", Scope.ALL)
    handle = s.export(plan, path=tmp_path / "a.csv", fmt="csv")
    with pytest.raises(SessionBusy):
        s.export(plan, path=tmp_path / "b.csv", fmt="csv")
    with pytest.raises(SessionBusy):
        s.run(plan)
    assert s.state is SessionState.RUNNING
    release.set()
    finish(handle)
    s._mark_lost("x")
    with pytest.raises(PlanRejected):
        s.export(plan, path=tmp_path / "c.csv", fmt="csv")
    s.close()
    with pytest.raises(SessionClosed):
        s.export(plan, path=tmp_path / "d.csv", fmt="csv")


def test_cancelar_a_mitad_no_deja_archivo_parcial(tmp_path):
    holder = []
    ready = threading.Event()

    def hook(page):
        if page == 2:
            ready.wait(10)
            holder[0].cancel()

    rig, s = make(fetch_size=2, fetch_hook=hook)
    plan = s.plan("SELECT 1", Scope.ALL)
    handle = s.export(plan, path=tmp_path / "a.csv", fmt="csv")
    holder.append(handle)
    ready.set()
    done = finish(handle)
    assert done.status is RunStatus.CANCELLED
    assert only_files(tmp_path) == [] and rig.driver.cursors[0].closed
    fin = rig.of(ExportFinished)[0]
    assert fin.error == "exportación cancelada" and fin.bytes == 0
    assert s.state is SessionState.READY and rig.driver.cancel_calls >= 1


def test_cancelar_dentro_de_la_consulta(tmp_path):
    rig, s = make(block_on=["SELECT 1"])
    handle = s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "a.csv", fmt="csv")
    assert rig.driver.entered.wait(1.5)
    handle.cancel()
    assert finish(handle).status is RunStatus.CANCELLED and only_files(tmp_path) == []


def test_destino_existente_falla_sin_ejecutar_y_sin_tocarlo(tmp_path):
    target = tmp_path / "a.csv"
    target.write_text("previo")
    rig, s = make()
    done = finish(s.export(s.plan("SELECT 1", Scope.ALL), path=target, fmt="csv"))
    assert done.status is RunStatus.FAILED and target.read_text() == "previo"
    assert "ya existe" in rig.of(ExportFinished)[0].error and rig.driver.executed == []
    done = finish(s.export(s.plan("SELECT 1", Scope.ALL), path=target, fmt="csv", overwrite=True))
    assert done.status is RunStatus.COMPLETED and target.read_text().startswith("n,s")
    assert only_files(tmp_path) == ["a.csv"]


def test_conexion_perdida_a_mitad_marca_la_sesion_lost(tmp_path):
    def hook(page):
        if page == 2:
            raise ConnectionLost("se cayó el túnel")

    rig, s = make(fetch_size=2, fetch_hook=hook)
    done = finish(s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "a.csv", fmt="csv"))
    assert done.status is RunStatus.FAILED and s.state is SessionState.LOST
    assert only_files(tmp_path) == [] and "conexión" in rig.of(ExportFinished)[0].error


def test_el_archivo_exportado_y_los_logs_no_contienen_la_contrasena(tmp_path, caplog):
    caplog.set_level("DEBUG")
    rig, s = make()
    target = tmp_path / "a.ndjson"
    finish(s.export(s.plan("SELECT 1", Scope.ALL), path=target, fmt="ndjson"))
    assert PASSWORD not in target.read_text() and PASSWORD not in caplog.text
    assert PASSWORD not in repr(rig.events)


def test_error_del_servidor_sin_credenciales(tmp_path, caplog):
    caplog.set_level("DEBUG")
    rig, s = make(leak_on=["SELECT 1"])
    done = finish(s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "a.csv", fmt="csv"))
    fin = rig.of(ExportFinished)[0]
    assert done.status is RunStatus.FAILED and "***" in fin.error
    assert PASSWORD not in repr(rig.events) + caplog.text and s.state is SessionState.READY
    assert only_files(tmp_path) == []


def test_sentencia_sin_resultado_falla_claro(tmp_path):
    rig, s = make()
    plan = s.plan("SET @a = 1", Scope.ALL)
    conf = Confirmation(plan.plan_id, plan.confirm_text) if plan.needs_confirmation else None
    done = finish(s.export(plan, conf, path=tmp_path / "a.csv", fmt="csv"))
    assert done.status is RunStatus.FAILED and only_files(tmp_path) == []
    assert "resultado" in rig.of(ExportFinished)[0].error


def test_error_del_destino_no_se_confunde(tmp_path):
    rig, s = make()
    (tmp_path / "dir").mkdir()
    done = finish(
        s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "dir", fmt="csv", overwrite=True)
    )
    assert done.status is RunStatus.FAILED and "directorio" in rig.of(ExportFinished)[0].error


@pytest.mark.parametrize(
    ("setup", "outcome"),
    [
        ({}, "completed"),
        ({"leak_on": ["SELECT 1"]}, "failed"),
        ({"block_on": ["SELECT 1"]}, "cancelled"),
    ],
)
def test_historial_una_entrada_por_export(tmp_path, setup, outcome):
    rec = Recorder()
    rig, s = make(recorder=rec, **setup)
    handle = s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "a.csv", fmt="csv")
    if outcome == "cancelled":
        assert rig.driver.entered.wait(1.5)
        handle.cancel()
    finish(handle)
    assert rec.outcomes() == [outcome] and rec.texts() == ["SELECT 1"]
    assert PASSWORD not in repr(rec.entries)
    if outcome == "completed":
        assert rec.entries[0].rows_affected == 5


def test_historial_destino_existente_y_recorder_que_lanza(tmp_path):
    (tmp_path / "a.csv").write_text("x")
    rec = Recorder()
    rig, s = make(recorder=rec)
    finish(s.export(s.plan("SELECT 1", Scope.ALL), path=tmp_path / "a.csv", fmt="csv"))
    assert rec.outcomes() == ["failed"]
    bad = Recorder(raises=OSError("x"))
    rig2, s2 = make(recorder=bad)
    done = finish(s2.export(s2.plan("SELECT 1", Scope.ALL), path=tmp_path / "b.csv", fmt="csv"))
    assert done.status is RunStatus.COMPLETED and (tmp_path / "b.csv").exists()
    assert [type(e).__name__ for e in rig2.events].count("HistoryFailed") == 1


def test_bloqueado_no_registra_en_export_otra_vez(tmp_path):
    rec = Recorder()
    rig, s = make(POLICY_STRICT, rec)
    plan = s.plan("DROP TABLE x", Scope.ALL)
    for _ in range(2):
        with pytest.raises(PlanRejected):
            s.export(plan, path=tmp_path / "a.csv", fmt="csv")
    assert rec.outcomes() == ["blocked"]
