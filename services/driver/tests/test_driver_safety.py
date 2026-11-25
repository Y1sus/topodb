# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de seguridad del driver: multi-sentencia rechazada por el servidor y opción read_only.
import psycopg
import pymysql
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Seq, make_conn, table
from psycopg import errors as pg_errors
from pymysql.constants import CLIENT
from tdb_contracts import Statement, StatementKind
from tdb_driver import ConnectError, QueryError, open_driver
from tdb_driver import mysql_driver as my_mod
from tdb_driver import pg_driver as pg_mod

MULTI = "UPDATE pm SET id=9 WHERE id=1; DROP TABLE pm"
MULTI_SEL = "SELECT 1; SELECT 2"
READ_ONLY_SQL = "SET SESSION TRANSACTION READ ONLY"


def st(text, kind=StatementKind.OTHER):
    return Statement(text, kind)


def pg(**kw):
    srv = FakePgServer()
    srv.multi = {MULTI, MULTI_SEL}
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect, **kw)
    return srv, drv


@pytest.mark.parametrize(
    "text",
    [
        "INSERT INTO pm VALUES (1)",
        "CREATE TABLE pm2 (id int)",
        "SELECT * FROM pm",
        "WITH x AS (DELETE FROM pm RETURNING id) SELECT * FROM x",
        "SHOW search_path",
        "EXPLAIN SELECT 1",
        MULTI,
        MULTI_SEL,
    ],
)
def test_seguridad_pg_toda_ejecucion_viaja_en_pipeline(text):
    srv, drv = pg()
    srv.on("SELECT * FROM pm", table(2))
    try:
        drv.execute(st(text))
    except QueryError:
        pass
    assert srv.piped_log
    assert all(piped for _, piped in srv.piped_log)


@pytest.mark.parametrize("text", [MULTI, MULTI_SEL])
@pytest.mark.parametrize("kind", [StatementKind.OTHER, StatementKind.SELECT, StatementKind.UPDATE])
def test_seguridad_pg_multi_sentencia_se_rechaza_sin_ejecutar(text, kind):
    srv, drv = pg()
    with pytest.raises(QueryError) as info:
        drv.execute(st(text, kind))
    assert info.value.sqlstate == "42601"
    assert "multiple commands" in str(info.value)
    assert text not in srv.executed
    assert srv.connections[0].info.transaction_status.name == "IDLE"


@pytest.mark.parametrize("params", [None, (), []])
def test_seguridad_pg_multi_sentencia_rechazada_con_cualquier_params(params):
    srv, drv = pg()
    with pytest.raises(QueryError):
        drv.execute(st(MULTI), params=params)
    assert MULTI not in srv.executed


def test_seguridad_pg_driver_sigue_usable_tras_el_rechazo():
    srv, drv = pg()
    srv.on("SELECT 1", table(1))
    with pytest.raises(QueryError):
        drv.execute(st(MULTI))
    assert len(drv.execute(st("SELECT 1")).fetch().rows) == 1


def test_seguridad_pg_sentencia_unica_con_punto_y_coma_en_cadena_se_ejecuta():
    srv, drv = pg()
    text = "SELECT ';' AS x"
    srv.on(text, table(1))
    assert len(drv.execute(st(text)).fetch().rows) == 1
    assert text in srv.executed


def test_seguridad_pg_fallback_de_cursor_tambien_va_en_pipeline():
    srv, drv = pg()
    text = "SELECT * FROM pm"
    srv.on(text, Seq(pg_errors.SyntaxError("x"), table(1)))
    assert len(drv.execute(st(text, StatementKind.SELECT)).fetch().rows) == 1
    assert srv.piped_log and all(piped for _, piped in srv.piped_log)


def test_seguridad_pg_fallback_con_multi_sentencia_sigue_rechazado():
    srv, drv = pg()
    with pytest.raises(QueryError):
        drv.execute(st(MULTI_SEL, StatementKind.SELECT))
    assert MULTI_SEL not in srv.executed


def test_seguridad_pg_viajes_sin_cambio_para_dml_y_select():
    srv, drv = pg()
    srv.on("SELECT * FROM pm", table(3))
    drv.execute(st("INSERT INTO pm VALUES (1)", StatementKind.INSERT))
    assert srv.flights == 1
    drv.execute(st("SELECT * FROM pm", StatementKind.SELECT)).fetch()
    assert srv.flights == 3


def test_seguridad_pg_dml_en_transaccion_del_usuario_sigue_en_un_viaje():
    srv, drv = pg()
    drv.begin()
    before = srv.flights
    drv.execute(st("INSERT INTO pm VALUES (1)", StatementKind.INSERT))
    assert srv.flights - before == 1
    assert drv.in_transaction


def test_seguridad_pg_rechazo_en_transaccion_del_usuario_la_aborta():
    srv, drv = pg(autocommit=False)
    with pytest.raises(QueryError):
        drv.execute(st(MULTI))
    drv.rollback()
    assert not drv.in_transaction


def test_seguridad_pg_metadatos_usan_parametros_vinculados():
    srv, drv = pg()
    srv.on(drv.SQL_TABLES, table(1))
    drv.list_tables("public")
    assert srv.log[-1][2] == ("public",)


# --- read_only ---


def test_seguridad_read_only_por_defecto_es_falso():
    srv, drv = pg()
    assert drv.read_only is False
    assert srv.connect_kwargs[0]["read_only"] is False


@pytest.mark.parametrize("bad", ["si", 1, None])
def test_seguridad_read_only_exige_bool(bad):
    with pytest.raises(TypeError, match="read_only"):
        open_driver(make_conn(), PASSWORD, connect_factory=FakeMySqlServer().connect, read_only=bad)


def test_seguridad_pg_read_only_llega_a_la_fabrica_y_sobrevive_a_use_database():
    srv, drv = pg(read_only=True)
    assert drv.read_only is True
    drv.use_database("otra")
    assert [kw["read_only"] for kw in srv.connect_kwargs] == [True, True]
    assert srv.connect_kwargs[1]["database"] == "otra"


def _ignora_read_only(srv):
    return lambda **kw: srv.connect(**{**kw, "read_only": False})


def test_seguridad_pg_read_only_ignorado_por_la_fabrica_falla_cerrado():
    srv = FakePgServer()
    with pytest.raises(ConnectError, match="read_only no se aplicó"):
        open_driver(
            make_conn("postgresql"),
            PASSWORD,
            connect_factory=_ignora_read_only(srv),
            read_only=True,
        )
    assert srv.connections[0].closed


def test_seguridad_pg_use_database_que_pierde_read_only_conserva_la_conexion_anterior():
    srv = FakePgServer()
    calls = []

    def factory(**kw):
        calls.append(kw)
        return srv.connect(**{**kw, "read_only": len(calls) == 1})

    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=factory, read_only=True)
    with pytest.raises(ConnectError, match="read_only"):
        drv.use_database("otra")
    assert srv.connections[1].closed and not srv.connections[0].closed
    assert drv.ping()


def test_seguridad_pg_sin_parameter_status_consulta_show():
    class Cur:
        def fetchone(self):
            return ("on",)

    class Raw:
        info = type("I", (), {"parameter_status": lambda self, n: None})()
        queries = []

        def execute(self, q):
            self.queries.append(q)
            return Cur()

    _, drv = pg(read_only=True)
    raw = Raw()
    drv._verify_read_only(raw)
    assert raw.queries == ["SHOW default_transaction_read_only"]


def test_seguridad_pg_sin_libpq_con_pipeline_falla_cerrado(monkeypatch):
    srv = FakePgServer()
    monkeypatch.setattr(pg_mod, "has_pipeline", lambda: False)
    with pytest.raises(ConnectError, match="libpq 14"):
        open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    assert srv.connections[0].closed


class _Stub:
    info = type("I", (), {"parameter_status": lambda self, n: "on"})()

    def close(self):
        pass


def test_seguridad_pg_fabrica_por_defecto_pasa_options_de_solo_lectura(monkeypatch):
    seen = []
    monkeypatch.setattr(psycopg, "connect", lambda **kw: seen.append(kw) or _Stub())
    for ro in (True, False):
        open_driver(make_conn("postgresql"), PASSWORD, read_only=ro)
    assert seen[0]["options"] == pg_mod.READ_ONLY_OPTIONS == "-c default_transaction_read_only=on"
    assert "options" not in seen[1]


def test_seguridad_mysql_read_only_ejecuta_set_session_tras_conectar():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, read_only=True)
    assert drv.read_only is True
    assert srv.queries() == [READ_ONLY_SQL]
    drv.execute(st("SELECT 1"))
    assert srv.queries()[0] == READ_ONLY_SQL


def test_seguridad_mysql_sin_read_only_no_envia_set():
    srv = FakeMySqlServer()
    open_driver(make_conn("mariadb"), PASSWORD, connect_factory=srv.connect)
    assert srv.queries() == []


def test_seguridad_mysql_read_only_que_falla_cierra_y_lanza_connect_error():
    srv = FakeMySqlServer()
    srv.on(READ_ONLY_SQL, pymysql.err.OperationalError(1064, "syntax"))
    with pytest.raises(ConnectError):
        open_driver(make_conn(), PASSWORD, connect_factory=srv.connect, read_only=True)
    assert srv.connections[0].closed


# --- MULTI_STATEMENTS ---


class _RawConn:
    def __init__(self, flag):
        self.client_flag = flag
        self.events = []

    def connect(self):
        self.events.append(("connect", self.client_flag))

    def thread_id(self):
        return 1


@pytest.mark.parametrize(
    "initial",
    [0, CLIENT.CAPABILITIES, CLIENT.CAPABILITIES | CLIENT.MULTI_STATEMENTS],
)
def test_seguridad_mysql_nunca_activa_multi_statements(monkeypatch, initial):
    made, kwargs = [], []

    def fake_connect(**kw):
        kwargs.append(kw)
        made.append(_RawConn(initial))
        return made[-1]

    monkeypatch.setattr(my_mod.pymysql, "connect", fake_connect)
    open_driver(make_conn(), PASSWORD)
    assert kwargs[0]["defer_connect"] is True
    (event, flag_at_connect) = made[0].events[0]
    assert event == "connect"
    assert not flag_at_connect & CLIENT.MULTI_STATEMENTS
    assert not made[0].client_flag & CLIENT.MULTI_STATEMENTS
    assert flag_at_connect == initial & ~CLIENT.MULTI_STATEMENTS


def test_seguridad_mysql_conexion_de_cancelacion_tambien_limpia_el_bit(monkeypatch):
    made = []
    monkeypatch.setattr(
        my_mod.pymysql,
        "connect",
        lambda **kw: made.append(_RawConn(CLIENT.MULTI_STATEMENTS)) or made[-1],
    )
    drv = open_driver(make_conn(), PASSWORD)
    drv._default_factory(**drv._connect_kwargs(None))
    assert len(made) == 2
    assert all(not m.events[0][1] & CLIENT.MULTI_STATEMENTS for m in made)
