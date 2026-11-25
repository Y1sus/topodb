# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de cierre sin leer en MySQL: drenar en la misma conexión y KILL solo si es enorme.
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, make_conn, table
from tdb_contracts import Statement, StatementKind
from tdb_driver import open_driver

SEL = Statement("SELECT * FROM t", StatementKind.SELECT)


def my(rows, fetch_size=10):
    srv = FakeMySqlServer()
    srv.on(SEL.text, table(rows))
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    return srv, drv, fetch_size


def kills(srv):
    return [q for q in srv.queries() if q.startswith("KILL")]


@pytest.mark.parametrize("rows", [1, 5, 10])
def test_cierre_sin_leer_resultado_pequeno_no_abre_conexion_ni_kill(rows):
    srv, drv, fs = my(rows)
    for _ in range(20):
        drv.execute(SEL, fetch_size=fs).close()
    assert len(srv.connections) == 1
    assert kills(srv) == []


def test_cierre_sin_leer_enorme_hace_un_solo_kill():
    srv, drv, fs = my(5000)
    drv.execute(SEL, fetch_size=fs).close()
    assert len(kills(srv)) == 1
    assert len(srv.connections) == 2


def test_cierre_sin_leer_limite_exacto():
    srv, drv, fs = my(11)
    drv.execute(SEL, fetch_size=fs).close()
    assert len(kills(srv)) == 1


def test_drenado_acotado_en_memoria():
    srv, drv, _ = my(100000)
    drv.execute(SEL, fetch_size=5000).close()
    assert max(srv.fetch_sizes) <= 1000
    assert sum(srv.fetch_sizes) <= 5001
    assert len(kills(srv)) == 1


def test_cierre_a_medias_con_pocas_filas_restantes_no_hace_kill():
    srv, drv, fs = my(8)
    cur = drv.execute(SEL, fetch_size=fs)
    cur.fetch(2)
    cur.close()
    assert kills(srv) == []


def test_close_es_idempotente_y_la_conexion_se_reutiliza():
    srv, drv, fs = my(5)
    cur = drv.execute(SEL, fetch_size=fs)
    cur.close()
    cur.close()
    assert len(drv.execute(SEL, fetch_size=fs).fetch().rows) == 5
    assert len(srv.connections) == 1


def test_error_al_drenar_cae_en_kill(monkeypatch):
    srv, drv, fs = my(5)
    cur = drv.execute(SEL, fetch_size=fs)

    def boom(self, size=None):
        raise pymysql.err.OperationalError(2013, "lost")

    monkeypatch.setattr(type(srv.connections[0].cursors[-1]), "fetchmany", boom)
    cur.close()
    assert len(kills(srv)) == 1
    assert cur.closed
