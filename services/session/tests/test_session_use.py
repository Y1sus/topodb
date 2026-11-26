# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de un USE ejecutado dentro de un script: base activa, evento, reconexión y fallos.
# ruff: noqa: S105, S106
import functools
import sys
from pathlib import Path

import pymysql

sys.path.insert(0, str(Path(__file__).parents[2] / "driver" / "tests"))

from driver_fakes import FakeMySqlServer, Result, Seq  # noqa: E402
from driver_mongo_fakes import FakeMongoServer  # noqa: E402
from pymysql.constants import FIELD_TYPE  # noqa: E402
from session_fakes import ENV, PASSWORD, POLICY_OPEN, FakeStore, connection  # noqa: E402
from tdb_driver import open_driver  # noqa: E402
from tdb_session import (  # noqa: E402
    Confirmation,
    DatabaseChanged,
    ExportFormat,
    RunFinished,
    RunStatus,
    Scope,
    SessionState,
    StatementFinished,
    StatementStarted,
    open_session,
)

PROBE = "SELECT DATABASE()"


def answering(*names):
    """Servidor falso que contesta SELECT DATABASE() con cada nombre, en orden."""
    srv = FakeMySqlServer()
    results = [Result([("db", FIELD_TYPE.VAR_STRING, "text")], [(n,)]) for n in names]
    srv.on(PROBE, Seq(*results))
    return srv


def go(srv, engine="mysql", recorder=None):
    events = []
    session = open_session(
        connection(tunnel="none", engine=engine),
        ENV,
        POLICY_OPEN,
        secrets=FakeStore({"tdb/dev-db": PASSWORD}),
        on_event=events.append,
        driver_factory=functools.partial(open_driver, connect_factory=srv.connect),
        recorder=recorder,
    )
    return session, events


def finish(session, script):
    plan = session.plan(script, Scope.ALL)
    confirmation = Confirmation(plan.plan_id, plan.confirm_text)
    done = session.run(plan, confirmation).wait(1.5)
    assert done is not None
    return done


def trace(events):
    out = []
    for ev in events:
        if isinstance(ev, StatementStarted):
            out.append(f"start{ev.index}")
        elif isinstance(ev, StatementFinished):
            out.append(f"end{ev.index}")
        elif isinstance(ev, DatabaseChanged):
            out.append(f"db:{ev.database}")
        elif isinstance(ev, RunFinished):
            out.append("run")
    return out


def test_mysql_varios_use_actualizan_la_base_antes_de_la_sentencia_siguiente_y_al_reconectar():
    srv = answering("b", "c")
    session, events = go(srv)
    session.begin()
    done = finish(session, "USE b; SELECT 1; /* otra */ use `c`")
    assert done.status is RunStatus.COMPLETED
    assert session.database == "c" and session.in_transaction
    assert trace(events) == [
        *("start0", "db:b", "end0", "start1", "end1"),
        *("start2", "db:c", "end2", "run"),
    ]
    assert srv.queries().count(PROBE) == 2
    session.reconnect()
    assert srv.connect_kwargs[-1]["database"] == "c" and session.database == "c"


def test_mongo_use_emite_el_evento_y_reconnect_conserva_la_base():
    srv = FakeMongoServer()
    session, events = go(srv, "mongodb")
    finish(session, "use otra")
    assert session.database == "otra"
    assert trace(events) == ["start0", "db:otra", "end0", "run"]
    session.reconnect()
    assert session.database == "otra"


def test_use_que_falla_no_cambia_nada_ni_pregunta_la_base():
    srv = FakeMySqlServer()
    srv.on("USE zz", pymysql.err.OperationalError(1049, "Unknown database 'zz'"))
    session, events = go(srv)
    done = finish(session, "USE zz; SELECT 1")
    assert done.status is RunStatus.FAILED
    assert session.database == "app" and PROBE not in srv.queries()
    assert not [e for e in events if isinstance(e, DatabaseChanged)]


def test_base_indeterminable_no_reporta_la_anterior_y_lo_dice():
    srv = FakeMySqlServer()
    srv.on(PROBE, pymysql.err.OperationalError(1105, "fallo interno"))
    session, events = go(srv)
    session.use_database("previa")
    done = finish(session, "USE b")
    assert done.status is RunStatus.COMPLETED and "base activa" in done.message
    assert session.database is None
    assert DatabaseChanged(None) in events
    assert any("base activa" in w for w in done.reports[0].warnings)
    events.clear()
    session.reconnect()
    assert srv.connect_kwargs[-1]["database"] == "app"
    assert session.database == "app" and DatabaseChanged("app") in events


def test_conexion_perdida_al_preguntar_la_base_deja_lost_sin_base():
    srv = FakeMySqlServer()
    srv.on(PROBE, pymysql.err.OperationalError(2013, "Lost connection"))
    entries = []
    session, _ = go(srv, recorder=entries.append)
    done = finish(session, "USE b; SELECT 1")
    assert done.status is RunStatus.FAILED and len(done.reports) == 1
    assert done.reports[0].error is None
    assert session.state is SessionState.LOST and session.database is None
    assert "SELECT 1" not in srv.queries()
    assert [e.outcome.value for e in entries] == ["completed", "cancelled"]


def test_use_database_con_exito_recupera_una_base_indeterminada():
    srv = FakeMySqlServer()
    srv.on(PROBE, pymysql.err.OperationalError(1105, "fallo interno"))
    session, _ = go(srv)
    finish(session, "USE b")
    session.use_database("d")
    assert session.database == "d"


def test_exportar_un_use_tambien_actualiza_la_base(tmp_path):
    srv = answering("b")
    session, events = go(srv)
    plan = session.plan("USE b", Scope.ALL)
    done = session.export(plan, path=tmp_path / "x.csv", fmt=ExportFormat.CSV).wait(1.5)
    assert done is not None and done.status is RunStatus.FAILED
    assert session.database == "b" and DatabaseChanged("b") in events
