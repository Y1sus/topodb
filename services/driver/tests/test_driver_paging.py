# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de paginación del Cursor: has_more exacto, cursor opaco, tamaños, cierre y reutilización.
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn, table
from tdb_contracts import Statement, StatementKind
from tdb_driver import CursorClosed, open_driver

SEL = Statement("SELECT * FROM t", StatementKind.SELECT)


def mk(engine, n):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    srv.on(SEL.text, table(n))
    return srv, open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)


@pytest.fixture(params=["mysql", "postgresql"])
def engine(request):
    return request.param


def test_paginas_y_has_more(engine):
    srv, drv = mk(engine, 5)
    cur = drv.execute(SEL, fetch_size=2)
    p1, p2, p3 = cur.fetch(), cur.fetch(), cur.fetch()
    assert [len(p.rows) for p in (p1, p2, p3)] == [2, 2, 1]
    assert [p.has_more for p in (p1, p2, p3)] == [True, True, False]
    assert p1.cursor and p1.cursor == p2.cursor and p3.cursor is None
    assert [r[0] for p in (p1, p2, p3) for r in p.rows] == [0, 1, 2, 3, 4]
    assert [c.name for c in p1.columns] == ["id", "name"]


def test_multiplo_exacto_no_deja_pagina_vacia_ni_has_more_falso(engine):
    _, drv = mk(engine, 4)
    cur = drv.execute(SEL, fetch_size=2)
    a, b = cur.fetch(), cur.fetch()
    assert (a.has_more, b.has_more, len(b.rows)) == (True, False, 2)
    assert b.cursor is None
    c = cur.fetch()
    assert c.rows == () and not c.has_more


def test_vacio_y_un_solo_elemento(engine):
    _, drv = mk(engine, 0)
    cur = drv.execute(SEL)
    r = cur.fetch()
    assert r.rows == () and r.has_more is False and r.cursor is None
    assert [c.name for c in r.columns] == ["id", "name"]
    _, drv = mk(engine, 1)
    r = drv.execute(SEL).fetch()
    assert len(r.rows) == 1 and r.has_more is False


def test_nunca_pide_mas_de_fetch_size(engine):
    srv, drv = mk(engine, 25)
    cur = drv.execute(SEL, fetch_size=4)
    cur.fetch(10)
    cur.fetch(None)
    cur.fetch(100)
    assert max(srv.fetch_sizes) <= 4
    assert srv.fetch_sizes


def test_fetch_n_mayor_que_fetch_size_junta_chunks(engine):
    _, drv = mk(engine, 25)
    cur = drv.execute(SEL, fetch_size=4)
    r = cur.fetch(10)
    assert len(r.rows) == 10 and r.has_more
    assert len(cur.fetch(100).rows) == 15


def test_n_invalido(engine):
    _, drv = mk(engine, 3)
    cur = drv.execute(SEL)
    for bad in (0, -1):
        with pytest.raises(ValueError, match="n debe"):
            cur.fetch(bad)
    with pytest.raises(ValueError, match="fetch_size"):
        drv.execute(SEL, fetch_size=0)


def test_cursor_sin_resultados_poblado_rowcount(engine):
    srv, drv = mk(engine, 0)
    ins = Statement("INSERT INTO t VALUES (1)", StatementKind.INSERT)
    srv.on(ins.text, Result(rowcount=7))
    cur = drv.execute(ins)
    assert cur.columns == () and cur.rowcount == 7
    r = cur.fetch()
    assert r.rows == () and not r.has_more and r.columns == ()
    assert cur.elapsed >= 0


def test_select_rowcount_desconocido(engine):
    _, drv = mk(engine, 3)
    cur = drv.execute(SEL)
    assert cur.rowcount is None and cur.elapsed >= 0
    assert [c.name for c in cur.columns] == ["id", "name"]


def test_columnas_con_tipo_del_motor():
    _, drv = mk("mysql", 1)
    assert [c.type_name for c in drv.execute(SEL).columns] == ["LONG", "VAR_STRING"]
    _, drv = mk("postgresql", 1)
    assert [c.type_name for c in drv.execute(SEL).columns] == ["int4", "text"]


def test_close_idempotente_y_fetch_posterior_falla(engine):
    _, drv = mk(engine, 5)
    cur = drv.execute(SEL, fetch_size=2)
    cur.fetch()
    cur.close()
    cur.close()
    assert cur.closed
    with pytest.raises(CursorClosed):
        cur.fetch()


def test_context_manager_del_cursor(engine):
    _, drv = mk(engine, 5)
    with drv.execute(SEL, fetch_size=2) as cur:
        cur.fetch()
    assert cur.closed


def test_nueva_ejecucion_cierra_el_cursor_anterior(engine):
    _, drv = mk(engine, 5)
    first = drv.execute(SEL, fetch_size=2)
    first.fetch()
    second = drv.execute(SEL, fetch_size=2)
    assert first.closed and not second.closed
    assert len(second.fetch().rows) == 2


def test_cursor_agotado_libera_y_sigue_vacio(engine):
    _, drv = mk(engine, 2)
    cur = drv.execute(SEL, fetch_size=5)
    assert len(cur.fetch().rows) == 2
    assert not cur.has_more
    assert cur.fetch().rows == ()
    cur.close()


def test_parametros_se_pasan_vinculados(engine):
    srv, drv = mk(engine, 0)
    q = Statement("SELECT * FROM t WHERE a = %s AND b LIKE '100%%'")
    drv.execute(q, params=(5,))
    assert (q.text, (5,)) in [(t, p) for _, t, p in srv.log]
