# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de cancelación desde otro hilo: KILL QUERY en MySQL y cancel_safe en PostgreSQL.
import threading

import psycopg
import pytest
from driver_fakes import (
    PASSWORD,
    WAIT,
    FakeMySqlServer,
    FakePgServer,
    Hold,
    Result,
    make_conn,
    table,
)
from tdb_contracts import Statement, StatementKind
from tdb_driver import (
    CancelFailed,
    DriverClosed,
    QueryCancelled,
    open_driver,
)

SLOW = Statement("SELECT SLEEP(30)", StatementKind.SELECT)
OK = Statement("SELECT 1", StatementKind.SELECT)


def in_thread(fn):
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=run)
    th.start()
    return th, box


def mysql():
    srv = FakeMySqlServer()
    srv.on(SLOW.text, Hold())
    srv.on(OK.text, table(1))
    return srv, open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)


def pg(autocommit=True):
    srv = FakePgServer()
    srv.on(SLOW.text, Hold())
    srv.on(OK.text, table(1))
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, autocommit=autocommit, connect_factory=srv.connect
    )
    return srv, drv


def test_mysql_cancel_emite_kill_query_con_el_id_correcto():
    srv, drv = mysql()
    hold = srv.script[SLOW.text]
    th, box = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert not th.is_alive()
    assert isinstance(box["error"], QueryCancelled)
    kills = [(cid, q) for cid, q, _ in srv.log if q.startswith("KILL")]
    assert kills == [(4243, "KILL QUERY 4242")]
    assert len(srv.connections) == 2 and srv.connections[1].closed


def test_mysql_reutilizable_tras_cancelar():
    srv, drv = mysql()
    hold = srv.script[SLOW.text]
    th, _ = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    res = drv.execute(OK).fetch()
    assert len(res.rows) == 1
    assert drv.ping()


def test_mysql_conexion_de_cancelacion_usa_mismo_endpoint_y_credenciales():
    srv, drv = mysql()
    hold = srv.script[SLOW.text]
    th, _ = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    a, b = srv.connect_kwargs
    assert (a["host"], a["port"], a["user"], a["password"]) == (
        b["host"],
        b["port"],
        b["user"],
        b["password"],
    )
    assert b["autocommit"] is True


def test_cancel_sin_operacion_en_curso_no_hace_nada():
    srv, drv = mysql()
    drv.cancel()
    assert len(srv.connections) == 1
    assert not any(q.startswith("KILL") for q in srv.queries())


def test_mysql_cancel_durante_fetch():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    srv.on(OK.text, table(10))
    cur = drv.execute(OK, fetch_size=2)
    hold = Hold()
    original = srv.connections[0].cursors[-1].fetchmany

    def blocking(size=None):
        srv.connections[0].hold = hold
        hold.started.set()
        hold.release.wait(WAIT)
        srv.connections[0].hold = None
        if hold.interrupted:
            import pymysql

            raise pymysql.err.OperationalError(1317, "Query execution was interrupted")
        return original(size)

    srv.connections[0].cursors[-1].fetchmany = blocking
    th, box = in_thread(cur.fetch)
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert isinstance(box["error"], QueryCancelled)
    assert cur.closed
    assert drv.execute(OK).fetch().rows


def test_mysql_cancel_con_segunda_conexion_caida_da_error_claro():
    srv, drv = mysql()
    hold = srv.script[SLOW.text]
    th, box = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    import pymysql

    srv.connect_error = pymysql.err.OperationalError(2003, f"no route {PASSWORD}")
    with pytest.raises(CancelFailed) as ei:
        drv.cancel()
    assert PASSWORD not in str(ei.value)
    hold.release.set()
    th.join(WAIT)


def test_pg_cancel_usa_cancel_safe_y_conexion_reutilizable():
    srv, drv = pg()
    hold = srv.script[SLOW.text]
    th, box = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert isinstance(box["error"], QueryCancelled)
    assert box["error"].sqlstate == "57014"
    assert srv.connections[0].cancel_calls == 1
    assert len(srv.connections) == 1
    assert len(drv.execute(OK).fetch().rows) == 1
    assert not drv.in_transaction


def test_pg_cancel_en_cursor_con_nombre_revierte_la_transaccion_implicita():
    srv, drv = pg()
    srv.on("SELECT slow_named", Hold())
    hold = srv.script["SELECT slow_named"]
    th, box = in_thread(lambda: drv.execute(Statement("SELECT slow_named", StatementKind.SELECT)))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert isinstance(box["error"], QueryCancelled)
    assert "ROLLBACK" in srv.queries()
    assert not drv.in_transaction
    assert drv.execute(OK).fetch().rows


def test_pg_cancel_fallido_es_cancel_failed():
    srv, drv = pg()
    hold = srv.script[SLOW.text]
    th, _ = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    srv.cancel_error = psycopg.OperationalError(f"x {PASSWORD}")
    with pytest.raises(CancelFailed) as ei:
        drv.cancel()
    assert PASSWORD not in str(ei.value)
    hold.release.set()
    th.join(WAIT)


def test_cancel_tras_cerrar_lanza_driver_closed():
    _, drv = mysql()
    drv.close()
    with pytest.raises(DriverClosed):
        drv.cancel()


def test_close_con_consulta_en_curso_cancela_primero():
    srv, drv = mysql()
    hold = srv.script[SLOW.text]
    th, box = in_thread(lambda: drv.execute(SLOW))
    assert hold.started.wait(WAIT)
    drv.close()
    th.join(WAIT)
    assert any(q == "KILL QUERY 4242" for q in srv.queries())
    assert isinstance(box["error"], (QueryCancelled, DriverClosed))
    assert srv.connections[0].closed


def test_mysql_cancel_que_el_servidor_responde_sin_error_se_reporta_cancelada():
    srv = FakeMySqlServer()
    soft = Statement("SELECT SLEEP(30)", StatementKind.SELECT)
    srv.on(soft.text, Hold(soft=table(1)))
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    hold = srv.script[soft.text]
    th, box = in_thread(lambda: drv.execute(soft))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert isinstance(box["error"], QueryCancelled)
    assert drv.ping()


def test_cancel_no_reporta_cancelada_una_sentencia_sin_resultado():
    srv = FakeMySqlServer()
    dml = Statement("UPDATE t SET a = 1", StatementKind.UPDATE)
    srv.on(dml.text, Hold(soft=Result(rowcount=3)))
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    hold = srv.script[dml.text]
    th, box = in_thread(lambda: drv.execute(dml))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert "error" not in box
    assert box["value"].rowcount == 3


def test_flag_de_cancelacion_se_reinicia_en_la_operacion_siguiente():
    srv = FakeMySqlServer()
    soft = Statement("SELECT SLEEP(30)", StatementKind.SELECT)
    srv.on(soft.text, Hold(soft=table(1)))
    srv.on(OK.text, table(1))
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    hold = srv.script[soft.text]
    th, _ = in_thread(lambda: drv.execute(soft))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert len(drv.execute(OK).fetch().rows) == 1


def _engine(engine):
    return mysql() if engine == "mysql" else pg()


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_cancel_obsoleto_sin_nada_en_ejecucion_no_cancela_el_execute_siguiente(engine):
    srv, drv = _engine(engine)
    drv.cancel()
    drv.cancel()
    assert len(drv.execute(OK).fetch().rows) == 1


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_cancel_tardio_sobre_sentencia_sin_resultado_no_cancela_el_siguiente(engine):
    srv = FakeMySqlServer() if engine == "mysql" else FakePgServer()
    dml = Statement("UPDATE t SET a = 1", StatementKind.UPDATE)
    srv.on(dml.text, Hold(soft=Result(rowcount=1)))
    srv.on(OK.text, table(1))
    conn = make_conn("mysql" if engine == "mysql" else "postgresql")
    drv = open_driver(conn, PASSWORD, connect_factory=srv.connect)
    hold = srv.script[dml.text]
    th, box = in_thread(lambda: drv.execute(dml))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert box["value"].rowcount == 1
    drv.cancel()
    assert len(drv.execute(OK).fetch().rows) == 1


def test_pg_flag_de_cancelacion_se_reinicia_en_la_operacion_siguiente():
    srv = FakePgServer()
    soft = Statement("SELECT pg_sleep(30)", StatementKind.SELECT)
    srv.on(soft.text, Hold(soft=table(1)))
    srv.on(OK.text, table(1))
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    hold = srv.script[soft.text]
    th, box = in_thread(lambda: drv.execute(soft))
    assert hold.started.wait(WAIT)
    drv.cancel()
    th.join(WAIT)
    assert isinstance(box["error"], QueryCancelled)
    assert len(drv.execute(OK).fetch().rows) == 1
