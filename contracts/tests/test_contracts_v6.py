# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta del contrato v6: Tls, auth_source, proxy con credenciales y edición de filas.
# ruff: noqa: S105, S106
import copy
import dataclasses
import json

import pytest
from tdb_contracts import (
    SCHEMA_VERSION,
    ChangeSet,
    Connection,
    ContractError,
    EditKind,
    ProxySpec,
    RowChange,
    Tls,
    TlsMode,
)

BASE = {
    "id": "c1",
    "name": "C1",
    "engine": "postgresql",
    "host": "db.internal",
    "port": 5432,
    "user": "app",
    "environment": "production",
}
MONGO = {**BASE, "engine": "mongodb", "port": 27017}


def conn(**changes):
    data = copy.deepcopy(BASE)
    data.update(changes)
    return data


def path_of(cls, data):
    with pytest.raises(ContractError) as exc:
        cls.from_dict(data)
    return exc.value.path


def test_version_es_al_menos_6():
    assert SCHEMA_VERSION >= 6


def test_tls_por_defecto_se_omite_al_serializar():
    c = Connection.from_dict(BASE)
    assert c.tls == Tls() and c.tls.mode is TlsMode.DISABLED
    assert "tls" not in c.to_dict() and "auth_source" not in c.to_dict()
    explicit = Connection.from_dict(conn(tls={"mode": "disabled"}))
    assert explicit == c and "tls" not in explicit.to_dict()


@pytest.mark.parametrize(
    "tls",
    [
        {"mode": "required"},
        {"mode": "required", "client_cert_file": "/c.pem", "client_key_file": "/c.key"},
        {"mode": "verify_ca", "ca_file": "/ca.pem"},
        {
            "mode": "verify_full",
            "ca_file": "~/ca dir/ca.pem",
            "client_cert_file": "c",
            "client_key_file": "k",
        },
    ],
)
def test_tls_ida_y_vuelta(tls):
    c = Connection.from_dict(conn(tls=tls))
    assert c.to_dict()["tls"] == tls
    assert Connection.from_dict(c.to_dict()) == c


@pytest.mark.parametrize(
    ("tls", "path"),
    [
        ({"mode": "ssl"}, "tls.mode"),
        ({"mode": "verify_ca"}, "tls.ca_file"),
        ({"mode": "verify_full"}, "tls.ca_file"),
        ({"mode": "required", "ca_file": "/ca.pem"}, "tls.ca_file"),
        ({"mode": "disabled", "ca_file": "/ca.pem"}, "tls.ca_file"),
        (
            {"mode": "disabled", "client_cert_file": "/c", "client_key_file": "/k"},
            "tls.client_cert_file",
        ),
        ({"mode": "required", "client_cert_file": "/c"}, "tls.client_key_file"),
        ({"mode": "required", "client_key_file": "/k"}, "tls.client_cert_file"),
        ({"mode": "verify_ca", "ca_file": "-oProxyCommand=x"}, "tls.ca_file"),
        ({"mode": "verify_ca", "ca_file": ""}, "tls.ca_file"),
        ({"mode": "verify_ca", "ca_file": "/a\nb"}, "tls.ca_file"),
        ({"mode": "verify_ca", "ca_file": "/a\x00b"}, "tls.ca_file"),
        ({"mode": "verify_ca", "ca_file": "/a\x1bb"}, "tls.ca_file"),
        ({"mode": "verify_ca", "ca_file": "/" + "a" * 4096}, "tls.ca_file"),
        ({"mode": "verify_ca", "ca_file": 5}, "tls.ca_file"),
        (
            {
                "mode": "required",
                "client_cert_file": "/c",
                "client_key_file": "-----BEGIN KEY-----",
            },
            "tls.client_key_file",
        ),
        ({"mode": "required", "password": "x"}, "tls.password"),
        ({"mode": "required", "client_key_pem": "x"}, "tls.client_key_pem"),
        ({"ca_file": "/ca.pem"}, "tls.mode"),
        ("required", "tls"),
    ],
)
def test_tls_invalido(tls, path):
    assert path_of(Connection, conn(tls=tls)) == path


def test_tls_ruta_de_4096_caracteres_es_el_limite():
    ok = "/" + "a" * 4095
    assert Tls.from_dict({"mode": "verify_ca", "ca_file": ok}).ca_file == ok


def test_tls_es_inmutable():
    with pytest.raises(dataclasses.FrozenInstanceError):
        Tls().mode = TlsMode.REQUIRED


def test_auth_source_solo_mongodb():
    c = Connection.from_dict({**MONGO, "auth_source": "admin"})
    assert c.auth_source == "admin" and c.to_dict()["auth_source"] == "admin"
    assert Connection.from_dict(c.to_dict()) == c
    assert Connection.from_dict({**MONGO, "auth_source": "$external"}).auth_source == "$external"
    assert Connection.from_dict(MONGO).auth_source is None


@pytest.mark.parametrize("engine", ["mysql", "mariadb", "postgresql"])
def test_auth_source_con_otro_motor_da_error_claro(engine):
    with pytest.raises(ContractError) as exc:
        Connection.from_dict(conn(engine=engine, auth_source="admin"))
    assert exc.value.path == "auth_source"
    assert "solo válido con engine=mongodb" in exc.value.message and engine in exc.value.message


@pytest.mark.parametrize(
    "bad", ["", "ad min", "a/b", "$where", "$external2", "-x", "a" * 65, "a\nb", "a\x00", 5, None]
)
def test_auth_source_invalido(bad):
    assert path_of(Connection, {**MONGO, "auth_source": bad}) == "auth_source"


PROXY = {"kind": "proxy", "proxy": {"host": "p.local", "port": 1080}}


def proxy(**extra):
    return conn(tunnel={"kind": "proxy", "proxy": {**PROXY["proxy"], **extra}})


def test_proxy_sin_credenciales_no_cambia():
    c = Connection.from_dict(proxy())
    assert c.tunnel.proxy == ProxySpec("p.local", 1080)
    assert c.tunnel.proxy.to_dict() == {"host": "p.local", "port": 1080}


def test_proxy_con_credenciales_ida_y_vuelta():
    c = Connection.from_dict(proxy(user="socks.user", secret_ref="tdb/c1-proxy"))
    p = c.tunnel.proxy
    assert (p.user, p.secret_ref.ref) == ("socks.user", "tdb/c1-proxy")
    assert Connection.from_dict(c.to_dict()) == c
    assert c.to_dict()["tunnel"]["proxy"]["secret_ref"] == "tdb/c1-proxy"


@pytest.mark.parametrize(
    ("extra", "path"),
    [
        ({"user": "u"}, "tunnel.proxy.secret_ref"),
        ({"secret_ref": "tdb/x"}, "tunnel.proxy.user"),
        ({"user": "u", "secret_ref": "x"}, "tunnel.proxy.secret_ref"),
        ({"user": "", "secret_ref": "tdb/x"}, "tunnel.proxy.user"),
        ({"user": "-x", "secret_ref": "tdb/x"}, "tunnel.proxy.user"),
        ({"user": "a\nb", "secret_ref": "tdb/x"}, "tunnel.proxy.user"),
        ({"user": "u" * 256, "secret_ref": "tdb/x"}, "tunnel.proxy.user"),
        ({"user": "u", "secret_ref": "tdb/x", "password": "p"}, "tunnel.proxy.password"),
    ],
)
def test_proxy_credenciales_invalidas(extra, path):
    assert path_of(Connection, proxy(**extra)) == path


def test_contrasena_de_proxy_nunca_sale_en_to_dict():
    c = Connection.from_dict(proxy(user="u", secret_ref="tdb/x"))
    assert "password" not in json.dumps(c.to_dict()).lower()


# --- Edición de filas -------------------------------------------------------------------


def upd(**kw):
    return {"kind": "update", "key": {"id": 1}, "values": {"name": "x"}, **kw}


def test_rowchange_ida_y_vuelta_con_todos_los_tipos():
    values = {"a": None, "b": True, "c": 7, "d": 1.5, "e": "ñ", "f": b"\x00\xff", "g": 1.0}
    rc = RowChange(EditKind.UPDATE, {"id": 1}, values)
    wire = json.loads(json.dumps(rc.to_dict()))
    assert wire["values"]["f"] == {"$b64": "AP8="}
    again = RowChange.from_dict(wire)
    assert again == rc and again.to_dict() == rc.to_dict()
    assert [type(v) for v in again.values.values()] == [type(v) for v in values.values()]


def test_changeset_ida_y_vuelta_y_omite_database_nula():
    cs = ChangeSet(
        "t",
        None,
        [
            RowChange(EditKind.INSERT, {}, {"a": 1}),
            RowChange(EditKind.DELETE, {"id": 2}, {}),
        ],
    )
    assert "database" not in cs.to_dict()
    assert ChangeSet.from_dict(cs.to_dict()) == cs
    with_db = dataclasses.replace(cs, database="app")
    assert ChangeSet.from_dict(with_db.to_dict()) == with_db


def test_columna_llamada_password_es_valida():
    rc = RowChange.from_dict(upd(values={"password": "x", "pwd": 1}))
    assert set(rc.values) == {"password", "pwd"}


def test_changeset_es_inmutable_y_copia_defensiva():
    key = {"id": 1}
    rc = RowChange(EditKind.DELETE, key, {})
    key["id"] = 2
    assert rc.key == {"id": 1}
    cs = ChangeSet("t", None, [rc])
    assert isinstance(cs.changes, tuple)
    with pytest.raises(dataclasses.FrozenInstanceError):
        cs.table = "otra"
    assert hash(cs) == hash(ChangeSet("t", None, [rc]))


def test_valores_iguales_en_python_pero_de_otro_tipo_se_conservan():
    rc = RowChange.from_dict(upd(values={"a": 1, "b": True, "c": 1.0}))
    assert [type(v) for v in rc.values.values()] == [int, bool, float]


@pytest.mark.parametrize(
    ("change", "path"),
    [
        ({"kind": "upsert"}, "changes[0].kind"),
        ({"key": {}}, "changes[0].key"),
        ({"values": {}}, "changes[0].values"),
        ({"kind": "insert", "key": {"id": 1}}, "changes[0].key"),
        ({"kind": "insert", "key": {}, "values": {}}, "changes[0].values"),
        ({"kind": "delete", "values": {"a": 1}}, "changes[0].values"),
        ({"kind": "delete", "key": {}, "values": {}}, "changes[0].key"),
        ({"key": {"id": None}}, "changes[0].key.id"),
        ({"values": {"a": float("nan")}}, "changes[0].values.a"),
        ({"values": {"a": float("inf")}}, "changes[0].values.a"),
        ({"values": {"a": float("-inf")}}, "changes[0].values.a"),
        ({"values": {"a": 2**64}}, "changes[0].values.a"),
        ({"values": {"a": "x" * ((1 << 20) + 1)}}, "changes[0].values.a"),
        ({"values": {"a": "\ud800"}}, "changes[0].values.a"),
        ({"values": {"a": [1]}}, "changes[0].values.a"),
        ({"values": {"a": {"x": 1}}}, "changes[0].values.a"),
        ({"values": {"a": {"$b64": "***"}}}, "changes[0].values.a"),
        ({"values": {"a": {"$b64": "AA==", "x": 1}}}, "changes[0].values.a"),
        ({"values": {"": 1}}, "changes[0].values."),
        ({"values": {"a\x00": 1}}, "changes[0].values.a\x00"),
        ({"values": {"c" * 129: 1}}, "changes[0].values." + "c" * 129),
        ({"key": {"": 1}}, "changes[0].key."),
        ({"values": {1: 1}}, "changes[0].values"),
        ({"typo": 1}, "changes[0].typo"),
        ({"password": "x"}, "changes[0].password"),
        ({"key": [1]}, "changes[0].key"),
    ],
)
def test_rowchange_invalido(change, path):
    data = {"table": "t", "changes": [upd(**change)]}
    assert path_of(ChangeSet, data) == path


def test_binario_en_su_limite_y_pasado_el_limite():
    ok = RowChange(EditKind.INSERT, {}, {"a": b"\x00" * (1 << 20), "b": "x" * (1 << 20)})
    assert ChangeSet.from_dict(ChangeSet("t", None, [ok]).to_dict()).changes[0] == ok
    with pytest.raises(ContractError):
        RowChange(EditKind.INSERT, {}, {"a": b"\x00" * ((1 << 20) + 1)})


@pytest.mark.parametrize(
    ("data", "path"),
    [
        ({"table": "t", "changes": []}, "changes"),
        ({"table": "t", "changes": None}, "changes"),
        ({"table": "t", "changes": "x"}, "changes"),
        ({"table": "t", "changes": {"a": 1}}, "changes"),
        ({"table": "t"}, "changes"),
        ({"changes": [upd()]}, "table"),
        ({"table": "", "changes": [upd()]}, "table"),
        ({"table": "a\x00", "changes": [upd()]}, "table"),
        ({"table": "t" * 129, "changes": [upd()]}, "table"),
        ({"table": "t", "database": "", "changes": [upd()]}, "database"),
        ({"table": "t", "database": 3, "changes": [upd()]}, "database"),
        ({"table": "t", "changes": [upd()], "extra": 1}, "extra"),
        ({"table": "t", "changes": [upd()], "password": "x"}, "password"),
        ({"table": "t", "changes": [7]}, "changes[0]"),
        ("t", ""),
    ],
)
def test_changeset_invalido(data, path):
    assert path_of(ChangeSet, data) == path


def test_limite_de_5000_cambios():
    one = {"kind": "delete", "key": {"id": 1}}
    ok = ChangeSet.from_dict({"table": "t", "changes": [one] * 5000})
    assert len(ok.changes) == 5000
    assert path_of(ChangeSet, {"table": "t", "changes": [one] * 5001}) == "changes"
    with pytest.raises(ContractError):
        ChangeSet("t", None, [RowChange.from_dict(one)] * 5001)


def test_constructor_directo_valida_igual_que_from_dict():
    with pytest.raises(ContractError):
        RowChange("update", {"id": 1}, {"a": 1})
    with pytest.raises(ContractError):
        RowChange(EditKind.UPDATE, {"id": 1}, {"a": object()})
    with pytest.raises(ContractError):
        ChangeSet("t", None, ["no es RowChange"])
