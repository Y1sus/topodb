# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de preview_edits y apply_edits: guard, confirmación, historial, errores y estado.
# ruff: noqa: S105, S106
import threading

import pytest
from phase5_fakes import Recorder, Rig5
from session_fakes import PASSWORD, POLICY_OPEN, POLICY_RO, connection
from tdb_contracts import (
    Action,
    ChangeSet,
    EditKind,
    HistoryEntry,
    HistoryOutcome,
    Policy,
    Risk,
    RowChange,
    StatementKind,
)
from tdb_driver import ConnectionLost, EditError, QueryCancelled
from tdb_session import (
    Confirmation,
    ConfirmationRequired,
    EditFailed,
    PlanRejected,
    SessionBusy,
    SessionClosed,
    SessionState,
)

UPD = RowChange(EditKind.UPDATE, {"id": 5}, {"name": "x"})
INS = RowChange(EditKind.INSERT, {}, {"name": "y"})
DEL = RowChange(EditKind.DELETE, {"id": 7}, {})
CS = ChangeSet("t", None, (UPD, INS, DEL))
POLICY_CONFIRM = Policy(name="dev", rules=((Risk.WRITE, Action.CONFIRM),))
POLICY_TYPING = Policy(name="dev", rules=((Risk.WRITE, Action.CONFIRM_TYPING_NAME),))
POLICY_BLOCK = Policy(name="dev", rules=((Risk.WRITE, Action.BLOCK),))


def setup(policy=POLICY_OPEN, recorder="new", **driver_kwargs):
    rec = Recorder() if recorder == "new" else recorder
    rig = Rig5(driver_kwargs=driver_kwargs)
    return rig, rec, rig.open(policy=policy, recorder=rec)


def test_preview_es_puro_y_muestra_el_sql_exacto_sin_tocar_el_driver():
    rig, _, s = setup()
    out = s.preview_edits(CS)
    assert out == (
        "UPDATE `t` SET `name` = 'x' WHERE `id` = 5",
        "INSERT INTO `t` (`name`) VALUES ('y')",
        "DELETE FROM `t` WHERE `id` = 7",
    )
    assert rig.driver.edits == []
    s.close()
    with pytest.raises(SessionClosed):
        s.preview_edits(CS)


def test_apply_ok_aplica_en_el_driver_y_escribe_una_entrada_de_historial():
    rig, rec, s = setup()
    result = s.apply_edits(CS)
    assert (result.applied, result.statements) == (3, s.preview_edits(CS))
    assert result.elapsed >= 0 and rig.driver.edits == [CS]
    (entry,) = rec.entries
    assert entry.outcome is HistoryOutcome.COMPLETED and entry.rows_affected == 3
    assert entry.kind is StatementKind.OTHER and entry.tables == ("t",)
    assert entry.risks == (Risk.WRITE,) and not entry.confirmed
    assert entry.text == ";\n".join(result.statements)
    assert HistoryEntry.from_dict(entry.to_dict()) == entry


def test_valores_largos_se_recortan_a_80_y_las_contrasenas_no_llegan_al_historial():
    _, rec, s = setup()
    change = RowChange(
        EditKind.UPDATE,
        {"id": 1},
        {"bio": "x" * 500, "password": "hunter2-super", "token": PASSWORD},
    )
    s.apply_edits(ChangeSet("users", None, (change,)))
    (entry,) = rec.entries
    assert "x" * 81 not in entry.text and "x" * 80 + "…" in entry.text
    assert "hunter2-super" not in entry.text and PASSWORD not in entry.text
    assert entry.redacted


def test_read_only_y_block_rechazan_con_entrada_blocked_y_sin_tocar_el_driver():
    for policy in (POLICY_RO, POLICY_BLOCK):
        rig, rec, s = setup(policy)
        with pytest.raises(PlanRejected) as exc:
            s.apply_edits(CS)
        assert not isinstance(exc.value, ConfirmationRequired)
        assert rig.driver.edits == [] and rec.outcomes() == ["blocked"]


def test_produccion_pide_confirmacion_y_la_exacta_la_destraba_una_sola_vez():
    rig, rec, s = setup(POLICY_TYPING)
    with pytest.raises(ConfirmationRequired) as exc:
        s.apply_edits(CS)
    need = exc.value
    assert need.action is Action.CONFIRM_TYPING_NAME and need.confirm_text == "develop"
    assert rig.driver.edits == [] and rec.entries == []
    for wrong in (Confirmation(need.plan_id, "otra"), Confirmation(need.plan_id + 1, "develop")):
        with pytest.raises(PlanRejected):
            s.apply_edits(CS, wrong)
    other = ChangeSet("t", None, (UPD,))
    with pytest.raises(PlanRejected):
        s.apply_edits(other, Confirmation(need.plan_id, "develop"))
    assert s.apply_edits(CS, Confirmation(need.plan_id, "develop")).applied == 3
    assert rec.entries[0].confirmed and rec.entries[0].action is Action.CONFIRM_TYPING_NAME
    with pytest.raises(PlanRejected):
        s.apply_edits(CS, Confirmation(need.plan_id, "develop"))


def test_confirm_simple_y_no_acepta_la_confirmacion_de_un_plan_de_run():
    rig, _, s = setup(POLICY_CONFIRM)
    plan = s.plan("DELETE FROM t WHERE id = 1", __import__("tdb_session").Scope.ALL)
    with pytest.raises(PlanRejected):
        s.apply_edits(CS, Confirmation(plan.plan_id))
    with pytest.raises(ConfirmationRequired) as exc:
        s.apply_edits(CS)
    assert exc.value.confirm_text is None and exc.value.plan_id != plan.plan_id
    assert s.apply_edits(CS, Confirmation(exc.value.plan_id)).applied == 3


def test_fallo_del_driver_da_edit_failed_con_indice_historial_failed_y_sesion_lista():
    err = EditError(f"cambio 2 de 3: fila no existe {PASSWORD}", index=1)
    rig, rec, s = setup(edit_error=err)
    with pytest.raises(EditFailed) as exc:
        s.apply_edits(CS)
    assert exc.value.index == 1 and PASSWORD not in str(exc.value)
    assert rec.outcomes() == ["failed"] and PASSWORD not in (rec.entries[0].error or "")
    assert s.state is SessionState.READY


def test_cancelado_y_conexion_perdida():
    rig, rec, s = setup(edit_error=QueryCancelled())
    with pytest.raises(EditFailed):
        s.apply_edits(CS)
    assert rec.outcomes() == ["cancelled"]
    rig, rec, s = setup(edit_error=ConnectionLost("se perdió la conexión"))
    with pytest.raises(ConnectionLost):
        s.apply_edits(CS)
    assert s.state is SessionState.LOST and rec.outcomes() == ["failed"]
    with pytest.raises(Exception, match="reconnect"):
        s.apply_edits(CS)


def test_con_ejecucion_en_curso_lanza_session_busy_sin_tocar_el_driver():
    rig, _, s = setup(block_on=["SELECT 1"])
    handle = s.run(s.plan("SELECT 1", __import__("tdb_session").Scope.ALL))
    assert rig.driver.entered.wait(1.5)
    with pytest.raises(SessionBusy):
        s.apply_edits(CS)
    assert rig.driver.edits == []
    handle.cancel()
    assert handle.wait(1.5) is not None
    assert threading.active_count() >= 1


def test_mongo_nombre_con_operador_se_rechaza_antes_del_guard():
    rig = Rig5()
    s = rig.open(conn=connection(engine="mongodb"))
    bad = ChangeSet("c", None, (RowChange(EditKind.DELETE, {"$where": "x"}, {}),))
    with pytest.raises(EditFailed):
        s.preview_edits(bad)
    with pytest.raises(EditFailed):
        s.apply_edits(bad)
    assert rig.driver.edits == []
    ok = ChangeSet("c", "app", (UPD,))
    assert s.preview_edits(ok) == (
        'db.getSiblingDB("app").getCollection("c").updateOne({"id": 5}, {"$set": {"name": "x"}})',
    )
