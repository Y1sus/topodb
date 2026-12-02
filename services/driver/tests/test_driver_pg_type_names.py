# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tipos de usuario en resultados de PostgreSQL: el nombre en lugar del oid, sin romper la sesión.
from driver_fakes import PASSWORD, FakePgServer, Result, make_conn
from psycopg import errors as pg_errors
from tdb_contracts import Statement, StatementKind
from tdb_driver import open_driver
from tdb_driver.pg_driver import PgDriver

SEL = Statement("SELECT * FROM t", StatementKind.SELECT)
COLS = [("id", 23, "int4"), ("m", 16400, "16400"), ("ms", 16399, "16399")]
NAMES = [("oid", 20, "int8"), ("format_type", 25, "text")]


def pg(names):
    srv = FakePgServer()
    srv.on(SEL.text, Result(COLS, [(1, "a", "{a}")]))
    srv.on(PgDriver.SQL_TYPE_NAMES, names)
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, autocommit=True, connect_factory=srv.connect
    )
    return srv, drv


def types(drv):
    cur = drv.execute(SEL, fetch_size=1000)
    try:
        return [c.type_name for c in cur.columns]
    finally:
        cur.close()


def asked(srv):
    return [p for _, q, p in srv.log if q == PgDriver.SQL_TYPE_NAMES]


def test_tipos_de_usuario_salen_con_nombre_y_se_consultan_una_vez():
    srv, drv = pg(Result(NAMES, [(16400, "app.mood"), (16399, "app.mood[]")]))
    for _ in range(2):
        assert types(drv) == ["int4", "app.mood", "app.mood[]"]
    assert asked(srv) == [([16399, 16400],)]
    assert "SAVEPOINT" not in srv.queries()


def test_en_transaccion_del_usuario_la_consulta_va_en_savepoint():
    srv, drv = pg(Result(NAMES, [(16400, "mood"), (16399, "mood[]")]))
    drv.begin()
    assert types(drv) == ["int4", "mood", "mood[]"]
    assert "SAVEPOINT" in srv.queries() and drv.in_transaction


def test_si_falla_la_consulta_queda_el_numero_y_la_transaccion_sigue():
    srv, drv = pg(pg_errors.InsufficientPrivilege("permiso denegado"))
    drv.begin()
    assert types(drv) == ["int4", "16400", "16399"]
    assert drv.in_transaction


def test_sin_tipos_desconocidos_no_hay_consulta_extra():
    srv, drv = pg(Result(NAMES, []))
    srv.on(SEL.text, Result(COLS[:1], [(1,)]))
    assert types(drv) == ["int4"]
    assert asked(srv) == []
