# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de advertencias y filas afectadas por sentencia: MySQL, PostgreSQL y MongoDB con dobles.
import pytest
from driver_fakes import PASSWORD, FakeMySqlServer, FakePgServer, Result, make_conn, table
from driver_mongo_fakes import FakeMongoServer, result
from tdb_contracts import MAX_WARNING_LEN, MAX_WARNINGS, Statement
from tdb_driver import open_driver

UPDATE = "UPDATE t SET a = 1"


def test_mysql_llena_advertencias_y_filas():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    rows = [("Warning", 1265, "Data truncated for column 'a' at row 1")]
    srv.on(UPDATE, Result(rowcount=3, warnings=rows))
    cur = drv.execute(Statement(UPDATE))
    assert cur.rowcount == 3
    assert cur.warnings == ("Warning 1265: Data truncated for column 'a' at row 1",)


def test_mysql_sin_advertencias_no_consulta_show_warnings():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    srv.on(UPDATE, Result(rowcount=0))
    srv.on("SELECT 1", table(1))
    assert drv.execute(Statement(UPDATE)).warnings == ()
    assert drv.execute(Statement("SELECT 1")).warnings == ()
    assert "SHOW WARNINGS" not in srv.queries()


def test_mysql_acota_redacta_y_normaliza():
    srv = FakeMySqlServer()
    drv = open_driver(make_conn(), PASSWORD, connect_factory=srv.connect)
    many = [("Note", 1000 + i, f"w{i}") for i in range(40)]
    many[0] = ("Warning", 1, f"clave {PASSWORD}\nsalto " + "x" * 500)
    srv.on(UPDATE, Result(rowcount=1, warnings=many))
    out = drv.execute(Statement(UPDATE)).warnings
    assert len(out) == MAX_WARNINGS
    assert PASSWORD not in out[0] and "***" in out[0] and "\n" not in out[0]
    assert all(len(w) <= MAX_WARNING_LEN for w in out)


@pytest.mark.parametrize("level", ["NOTICE", "WARNING"])
def test_postgres_recoge_avisos(level):
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    srv.on("DROP TABLE IF EXISTS t", Result(rowcount=-1, warnings=[(level, "no existe")]))
    srv.on("DELETE FROM t", Result(rowcount=0))
    cur = drv.execute(Statement("DROP TABLE IF EXISTS t"))
    assert cur.warnings == (f"{level}: no existe",)
    again = drv.execute(Statement("DELETE FROM t"))
    assert again.warnings == () and again.rowcount == 0


def test_postgres_ignora_niveles_informativos():
    srv = FakePgServer()
    drv = open_driver(make_conn("postgresql"), PASSWORD, connect_factory=srv.connect)
    srv.on("SELECT 1", Result(warnings=[("INFO", "x"), ("LOG", "y")]))
    assert drv.execute(Statement("SELECT 1")).warnings == ()


def test_mongo_write_concern_error_y_conteos():
    srv = FakeMongoServer()
    drv = open_driver(
        make_conn("mongodb", port=27017), PASSWORD, ("127.0.0.1", 40001), database="app",
        connect_factory=srv.connect,
    )  # fmt: skip
    wc = {"writeConcernError": {"code": 64, "errmsg": "waiting for replication timed out"}}
    srv.results["update_many"] = result(
        matched_count=4, modified_count=3, upserted_id=None, raw_result=wc
    )
    srv.results["delete_many"] = result(deleted_count=2, raw_result={"n": 2})
    cur = drv.execute(Statement("db.u.updateMany({}, {$set: {a: 1}})"))
    assert cur.rowcount == 3 and cur.warnings == (
        "writeConcernError: waiting for replication timed out",
    )
    done = drv.execute(Statement("db.u.deleteMany({a: 1})"))
    assert done.rowcount == 2 and done.warnings == ()
