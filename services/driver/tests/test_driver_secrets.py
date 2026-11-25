# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de que la contraseña nunca aparece en repr, errores ni logs (caplog en DEBUG).
import logging

import psycopg
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, make_conn, table
from tdb_contracts import Statement, StatementKind
from tdb_driver import DriverError, open_driver


def scenario(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    srv.on("SELECT 1", table(3))
    boom = (
        psycopg.OperationalError(f"fail {PASSWORD}")
        if engine == "postgresql"
        else pymysql.err.OperationalError(2013, f"lost {PASSWORD}")
    )
    srv.on("SELECT boom", boom)
    drv = open_driver(make_conn(engine), PASSWORD, ("127.0.0.1", 5000), connect_factory=srv.connect)
    return srv, drv


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_password_no_aparece_en_repr_ni_errores_ni_logs(engine, caplog):
    caplog.set_level(logging.DEBUG, logger="tdb_driver")
    caplog.set_level(logging.DEBUG)
    srv, drv = scenario(engine)
    seen = [repr(drv), str(drv)]
    cur = drv.execute(Statement("SELECT 1", StatementKind.SELECT), fetch_size=1)
    seen += [repr(cur), repr(cur.fetch())]
    cur.close()
    with pytest.raises(DriverError) as ei:
        drv.execute(Statement("SELECT boom"))
    seen += [str(ei.value), repr(ei.value)]
    drv.close()
    seen += [r.getMessage() for r in caplog.records]
    seen += [str(r.exc_info[1]) for r in caplog.records if r.exc_info]
    assert caplog.records, "se esperaban logs DEBUG para que la prueba sea significativa"
    for text in seen:
        assert PASSWORD not in text


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_no_se_loguea_el_texto_de_la_sentencia(engine, caplog):
    caplog.set_level(logging.DEBUG)
    srv, drv = scenario(engine)
    literal = "tok_live_abc123"
    srv.on(f"SELECT '{literal}'", table(1))
    drv.execute(Statement(f"SELECT '{literal}'")).close()
    assert all(literal not in r.getMessage() for r in caplog.records)
