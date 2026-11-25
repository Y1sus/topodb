# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de escape de identificadores, cambio de base y metadatos (con inyección en nombres).
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn
from tdb_driver import QueryError, open_driver, quote_mysql, quote_pg

HOSTILE = [
    "plain",
    "back`tick",
    "``",
    "x`; DROP TABLE users; --",
    'dq"uote',
    '"; DROP TABLE users; --',
    "space name",
    "semi;colon",
    "ñandú_日本語",
    "tab\tnew\nline",
    "quote'single",
    "back\\slash",
    "%s",
]


@pytest.mark.parametrize("name", HOSTILE)
def test_quote_mysql_duplica_backticks(name):
    q = quote_mysql(name)
    assert q[0] == q[-1] == "`"
    assert q[1:-1].replace("``", "").count("`") == 0
    assert q[1:-1].replace("``", "`") == name


@pytest.mark.parametrize("name", HOSTILE)
def test_quote_pg_duplica_comillas(name):
    q = quote_pg(name)
    assert q[0] == q[-1] == '"'
    assert q[1:-1].replace('""', "").count('"') == 0
    assert q[1:-1].replace('""', '"') == name


@pytest.mark.parametrize("bad", ["", "a\x00b", None, 5])
def test_identificador_invalido(bad):
    for fn in (quote_mysql, quote_pg):
        with pytest.raises(ValueError, match="identificador"):
            fn(bad)


@pytest.mark.parametrize("name", [n for n in HOSTILE if "\n" not in n and "\t" not in n])
def test_use_database_mysql_usa_select_db_sin_sql(name):
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    drv.use_database(name)
    assert srv.log[-1][1:] == ("SELECT_DB", name)
    assert not any(q.upper().startswith("USE ") for q in srv.queries())


def test_use_database_mysql_rechaza_nul():
    drv = open_driver(make_conn(), PASSWORD, connect_factory=FakeMySqlServer().connect)
    with pytest.raises(ValueError, match="control"):
        drv.use_database("a\x00b")


def test_use_database_pg_reconecta_a_la_base():
    srv = FakePgServer()
    drv = open_driver(
        make_conn("postgresql"), PASSWORD, ("127.0.0.1", 6000), connect_factory=srv.connect
    )
    first = srv.connections[0]
    drv.use_database("otra")
    assert first.closed
    kw = srv.connect_kwargs[1]
    assert (kw["database"], kw["host"], kw["port"], kw["password"]) == (
        "otra",
        "127.0.0.1",
        6000,
        PASSWORD,
    )
    drv.begin()
    with pytest.raises(Exception, match="transacción abierta"):
        drv.use_database("x")


def test_use_database_pg_con_fallo_deja_la_conexion_anterior():
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    import psycopg

    srv.connect_error = psycopg.OperationalError("no existe")
    with pytest.raises(Exception, match="no se pudo conectar"):
        drv.use_database("x")
    srv.connect_error = None
    assert not srv.connections[0].closed
    assert drv.ping()


def test_list_databases_y_tablas_con_parametros_vinculados():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    srv.on(drv.SQL_DATABASES, Result([("Database", 253, "")], [("a",), ("b",)]))
    srv.on(drv.SQL_TABLES, Result([("t", 253, "")], [("x",)]))
    assert drv.list_databases() == ["a", "b"]
    evil = "x`; DROP DATABASE a; --"
    assert drv.list_tables(evil) == ["x"]
    assert drv.list_tables() == ["x"]
    assert [p for _, q, p in srv.log if q == drv.SQL_TABLES] == [(evil,), (None,)]


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_describe_devuelve_columnas_o_error(engine):
    srv = FakePgServer() if engine == "postgresql" else FakeMySqlServer()
    drv = open_driver(make_conn(engine), PASSWORD, connect_factory=srv.connect)
    srv.on(
        drv.SQL_COLUMNS,
        Result([("n", 253, ""), ("t", 253, "")], [("id", "int"), ("name", "varchar(20)")]),
    )
    cols = drv.describe("users", "shop")
    assert [(c.name, c.type_name) for c in cols] == [("id", "int"), ("name", "varchar(20)")]
    assert [p for _, q, p in srv.log if q == drv.SQL_COLUMNS] == [("shop", "users")]
    srv.on(drv.SQL_COLUMNS, Result())
    with pytest.raises(QueryError, match="no existe"):
        drv.describe("nope")
