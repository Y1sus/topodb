# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de viajes de red en PostgreSQL: DECLARE/BEGIN/FETCH en pipeline y errores del servidor.
import pytest
from driver_fakes import PASSWORD, FakePgServer, make_conn, table
from psycopg import errors as pg_errors
from tdb_contracts import Statement, StatementKind
from tdb_driver import ConnectionLost, QueryError, open_driver

SEL = Statement("SELECT * FROM t", StatementKind.SELECT)
DML = Statement("INSERT INTO t VALUES (1)", StatementKind.INSERT)


def pg(autocommit=True):
    srv = FakePgServer()
    srv.on(SEL.text, table(5))
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, autocommit=autocommit, connect_factory=srv.connect
    )
    return srv, drv


def test_select_pequeno_cuesta_dos_viajes():
    srv, drv = pg()
    cur = drv.execute(SEL, fetch_size=1000)
    assert len(cur.fetch().rows) == 5
    cur.close()
    assert srv.flights == 2
    assert srv.fetch_sizes == [1000]
    assert not drv.in_transaction


def test_sentencia_sin_resultado_cuesta_un_viaje():
    srv, drv = pg()
    drv.execute(DML)
    assert srv.flights == 1
    assert srv.wire == [DML.text]


def test_resultado_grande_primera_pagina_en_dos_viajes_y_luego_uno_por_pagina():
    srv, drv = pg()
    srv.on(SEL.text, table(10))
    cur = drv.execute(SEL, fetch_size=3)
    assert srv.flights == 2
    page = cur.fetch()
    assert len(page.rows) == 3 and page.has_more
    assert srv.flights == 3
    assert max(srv.fetch_sizes) <= 3


def test_select_agotado_no_deja_transaccion_ni_cursor():
    srv, drv = pg()
    drv.execute(SEL, fetch_size=1000)
    assert srv.connections[0].info.transaction_status.name == "IDLE"
    assert srv.connections[0].portals == {}
    assert srv.queries() == ["BEGIN", SEL.text, "COMMIT"]


def test_en_transaccion_del_usuario_agotado_cierra_el_cursor_en_el_mismo_viaje():
    srv, drv = pg()
    drv.begin()
    before = srv.flights
    drv.execute(SEL, fetch_size=1000)
    assert srv.flights - before == 2
    assert srv.connections[0].portals == {}
    assert drv.in_transaction


def test_errores_del_servidor_en_pipeline_son_query_error_y_el_driver_sigue_vivo():
    srv, drv = pg()
    boom = Statement("SELECT 1/0", StatementKind.SELECT)
    srv.on(boom.text, pg_errors.DivisionByZero("division by zero"))
    srv.on("SELECT 1", table(1))
    with pytest.raises(QueryError):
        drv.execute(boom)
    assert srv.connections[0].info.transaction_status.name == "IDLE"
    assert len(drv.execute(Statement("SELECT 1", StatementKind.SELECT)).fetch().rows) == 1


def test_pipeline_abortado_no_se_traduce_como_conexion_perdida():
    srv, drv = pg()
    srv.on(SEL.text, pg_errors.PipelineAborted("pipeline aborted"))
    with pytest.raises(QueryError) as info:
        drv.execute(SEL)
    assert not isinstance(info.value, ConnectionLost)
    srv.on(SEL.text, table(1))
    assert drv.execute(SEL).fetch().rows


@pytest.mark.parametrize("rows,fetch_size", [(5, 1000), (10, 3)])
def test_select_en_transaccion_del_usuario_nunca_envia_commit_ni_begin(rows, fetch_size):
    srv, drv = pg()
    srv.on(SEL.text, table(rows))
    drv.begin()
    cur = drv.execute(SEL, fetch_size=fetch_size)
    cur.fetch()
    cur.close()
    sent = srv.queries()
    assert "COMMIT" not in sent
    assert sent.count("BEGIN") == 1
    assert drv.in_transaction
    drv.rollback()
    assert not drv.in_transaction
