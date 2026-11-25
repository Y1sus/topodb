# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de transacciones, cursores del servidor de PostgreSQL y cierre de cursores MySQL.
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn, table
from psycopg import errors as pg_errors
from tdb_contracts import Statement, StatementKind
from tdb_driver import DriverError, QueryError, open_driver
from tdb_driver.pg_driver import wants_server_cursor

SEL = Statement("SELECT * FROM t", StatementKind.SELECT)


def mysql(**kw):
    srv = FakeMySqlServer()
    srv.on(SEL.text, table(10))
    return srv, open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, **kw)


def pg(**kw):
    srv = FakePgServer()
    srv.on(SEL.text, table(10))
    return srv, open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect, **kw)


def test_mysql_begin_commit_rollback():
    srv, drv = mysql()
    assert not drv.in_transaction
    drv.begin()
    assert drv.in_transaction
    drv.commit()
    assert not drv.in_transaction
    drv.begin()
    drv.rollback()
    assert not drv.in_transaction
    assert [q for q in srv.queries() if q in ("BEGIN", "COMMIT", "ROLLBACK")] == [
        "BEGIN",
        "COMMIT",
        "BEGIN",
        "ROLLBACK",
    ]


def test_pg_begin_commit_rollback_en_autocommit():
    srv, drv = pg()
    drv.begin()
    assert drv.in_transaction
    drv.rollback()
    assert not drv.in_transaction
    drv.begin()
    drv.commit()
    assert not drv.in_transaction
    assert srv.queries() == ["BEGIN", "ROLLBACK", "BEGIN", "COMMIT"]


@pytest.mark.parametrize("make", [mysql, pg])
def test_begin_doble_falla(make):
    _, drv = make()
    drv.begin()
    with pytest.raises(DriverError, match="ya hay una transacción"):
        drv.begin()


def test_pg_sin_autocommit_abre_transaccion_al_primer_uso():
    _, drv = pg(autocommit=False)
    assert not drv.in_transaction
    drv.begin()
    assert drv.in_transaction
    drv.rollback()
    assert not drv.in_transaction


def test_commit_cierra_el_cursor_activo_antes():
    _, drv = pg()
    drv.begin()
    cur = drv.execute(SEL, fetch_size=2)
    cur.fetch()
    drv.commit()
    assert cur.closed
    assert not drv.in_transaction


def test_pg_select_en_autocommit_usa_cursor_con_nombre_en_transaccion_implicita():
    srv, drv = pg()
    cur = drv.execute(SEL, fetch_size=3)
    assert srv.queries() == ["BEGIN", SEL.text]
    assert not drv.in_transaction
    cur.fetch()
    cur.fetch()
    cur.fetch()
    cur.fetch()
    assert srv.queries()[-1] == "COMMIT"
    assert not drv.in_transaction
    assert srv.connections[0].info.transaction_status.name == "IDLE"


def test_pg_cursor_con_nombre_cerrado_antes_de_agotar_hace_commit_o_rollback():
    srv, drv = pg()
    cur = drv.execute(SEL, fetch_size=3)
    cur.fetch()
    cur.close()
    assert srv.queries()[-1] == "ROLLBACK"
    assert srv.connections[0].info.transaction_status.name == "IDLE"


def test_pg_select_dentro_de_transaccion_del_usuario_no_abre_otra():
    srv, drv = pg()
    drv.begin()
    cur = drv.execute(SEL, fetch_size=3)
    assert srv.queries() == ["BEGIN", SEL.text]
    cur.close()
    assert drv.in_transaction
    drv.rollback()


def test_pg_error_en_transaccion_del_usuario_la_deja_para_rollback():
    srv, drv = pg()
    srv.on("SELECT boom", pg_errors.UndefinedTable("nope"))
    drv.begin()
    with pytest.raises(QueryError):
        drv.execute(Statement("SELECT boom", StatementKind.SELECT))
    assert drv.in_transaction
    assert drv.ping()
    drv.rollback()
    assert not drv.in_transaction


def test_pg_error_en_select_sin_transaccion_limpia_la_implicita():
    srv, drv = pg()
    srv.on("SELECT boom", pg_errors.UndefinedTable("nope"))
    with pytest.raises(QueryError):
        drv.execute(Statement("SELECT boom", StatementKind.SELECT))
    assert srv.queries()[-1] == "ROLLBACK"
    assert not drv.in_transaction
    assert drv.execute(SEL).fetch().rows


def test_pg_dml_usa_cursor_normal_sin_transaccion_implicita():
    srv, drv = pg()
    ins = Statement("INSERT INTO t VALUES (1)", StatementKind.INSERT)
    srv.on(ins.text, Result(rowcount=1))
    cur = drv.execute(ins)
    assert cur.rowcount == 1
    assert srv.queries() == [ins.text]


def test_pg_with_que_modifica_usa_cursor_normal():
    srv, drv = pg()
    text = "WITH d AS (DELETE FROM t RETURNING id) SELECT * FROM d"
    srv.on(text, table(2))
    cur = drv.execute(Statement(text))
    assert srv.queries() == [text]
    assert len(cur.fetch().rows) == 2


def test_pg_fallback_si_declare_no_soportado_en_transaccion_implicita():
    srv, drv = pg()
    text = "SELECT 1; SELECT 2"
    srv.on(text, table(2))
    orig, first = srv.lookup, [True]

    def lookup(t):
        if t == text and first[0]:
            first[0] = False
            return pg_errors.SyntaxError("cannot insert multiple commands")
        return orig(t)

    srv.lookup = lookup
    cur = drv.execute(Statement(text, StatementKind.SELECT))
    assert srv.queries() == ["BEGIN", text, "ROLLBACK", text]
    assert len(cur.fetch().rows) == 2


@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        ("SELECT 1", StatementKind.SELECT, True),
        ("  /* c */ -- x\n (select 1)", StatementKind.OTHER, True),
        ("VALUES (1)", StatementKind.OTHER, True),
        ("TABLE t", StatementKind.OTHER, True),
        ("WITH a AS (SELECT 1) SELECT * FROM a", StatementKind.SELECT, True),
        ("WITH a AS (DELETE FROM t RETURNING 1) SELECT 1", StatementKind.SELECT, False),
        ("INSERT INTO t VALUES (1)", StatementKind.INSERT, False),
        ("SELECT 1", StatementKind.INSERT, False),
        ("SHOW server_version", StatementKind.OTHER, False),
        ("EXPLAIN SELECT 1", StatementKind.OTHER, False),
        ("selection_fn()", StatementKind.OTHER, False),
    ],
)
def test_wants_server_cursor(text, kind, expected):
    assert wants_server_cursor(Statement(text, kind)) is expected


def test_mysql_cerrar_cursor_a_medias_envia_kill_query_y_agotado_no():
    srv, drv = mysql()
    cur = drv.execute(SEL, fetch_size=3)
    cur.fetch()
    cur.close()
    assert "KILL QUERY 4242" in srv.queries()
    srv2, drv2 = mysql()
    cur2 = drv2.execute(SEL, fetch_size=50)
    cur2.fetch()
    cur2.close()
    assert not any(q.startswith("KILL") for q in srv2.queries())
    cur3 = drv2.execute(SEL, fetch_size=3)
    cur3.close()
    assert any(q.startswith("KILL") for q in srv2.queries())


def test_mysql_cursor_usa_sscursor():
    from pymysql.cursors import SSCursor

    _, drv = mysql()
    srv = drv._raw.server
    drv.execute(SEL)
    assert srv.connections[0].cursors[-1].cls is SSCursor
