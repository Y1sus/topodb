# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la construcción del cliente pymongo (sin red) y de que la clave no se filtra.
import logging

import pymongo
import pytest
from bson.codec_options import DatetimeConversion
from driver_fakes import PASSWORD, make_conn
from driver_mongo_fakes import FakeMongoServer
from pymongo import errors as mongo_errors
from tdb_contracts import Statement
from tdb_driver import ConnectError, DriverError, open_driver


class Recorder:
    instances: list = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        self.pinged = False
        Recorder.instances.append(self)

    @property
    def admin(self):
        return self

    def command(self, name, *a, **kw):
        if self.fail is not None:
            raise self.fail
        self.pinged = self.pinged or name == "ping"
        return {"version": "8.0.0"}

    fail = None

    def close(self):
        self.closed = True


@pytest.fixture
def recorder(monkeypatch):
    Recorder.instances = []
    Recorder.fail = None
    monkeypatch.setattr(pymongo, "MongoClient", Recorder)
    return Recorder


def conn():
    return make_conn("mongodb", port=27017)


def test_cliente_con_credenciales_como_kwargs_y_sin_uri(recorder):
    drv = open_driver(conn(), PASSWORD, ("127.0.0.1", 40001), connect_timeout=3.5)
    kw = recorder.instances[0].kwargs
    assert kw["host"] == "127.0.0.1" and kw["port"] == 40001
    assert kw["username"] == "app" and kw["password"] == PASSWORD and kw["authSource"] == "admin"
    assert kw["directConnection"] is True
    assert kw["serverSelectionTimeoutMS"] == 3500 and kw["connectTimeoutMS"] == 3500
    assert kw["socketTimeoutMS"] is None
    assert kw["retryReads"] is False and kw["retryWrites"] is False
    assert kw["tz_aware"] is True and kw["uuidRepresentation"] == "standard"
    assert kw["datetime_conversion"] is DatetimeConversion.DATETIME_AUTO
    assert not any(
        "mongodb://" in str(v) or PASSWORD in str(v) for k, v in kw.items() if k != "password"
    )
    assert recorder.instances[0].pinged
    assert PASSWORD not in repr(drv)


def test_sin_clave_no_hay_autenticacion(recorder):
    open_driver(conn(), None)
    kw = recorder.instances[0].kwargs
    assert "username" not in kw and "password" not in kw


def test_si_el_ping_falla_el_cliente_se_cierra_y_el_error_se_traduce(recorder):
    recorder.fail = mongo_errors.OperationFailure("Authentication failed.", 18)
    with pytest.raises(ConnectError) as ei:
        open_driver(conn(), PASSWORD)
    assert recorder.instances[0].closed and ei.value.sqlstate == "28000"


def test_password_no_aparece_en_repr_errores_ni_logs(caplog):
    caplog.set_level(logging.DEBUG)
    srv = FakeMongoServer()
    drv = open_driver(conn(), PASSWORD, connect_factory=srv.connect)
    srv.errors["find"] = mongo_errors.AutoReconnect(f"cae {PASSWORD}")
    seen = [repr(drv), str(drv)]
    with pytest.raises(DriverError) as ei:
        drv.execute(Statement("db.u.find()"))
    seen += [str(ei.value), repr(ei.value)]
    with pytest.raises(DriverError) as ei2:
        drv.execute(Statement("db.u.find({$where: 'x'})"))
    seen += [str(ei2.value)]
    drv.close()
    seen += [r.getMessage() for r in caplog.records]
    assert not [t for t in seen if PASSWORD in t]


def test_no_se_registra_el_texto_de_la_sentencia(caplog):
    caplog.set_level(logging.DEBUG, logger="tdb_driver")
    srv = FakeMongoServer()
    drv = open_driver(conn(), PASSWORD, connect_factory=srv.connect)
    drv.execute(Statement("db.u.find({secreto: 'valor-sensible'})")).close()
    assert not [r for r in caplog.records if "valor-sensible" in r.getMessage()]
