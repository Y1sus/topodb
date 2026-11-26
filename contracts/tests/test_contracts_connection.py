# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta del contrato Connection, Tunnel y SecretRef.
import copy
import dataclasses

import pytest
from tdb_contracts import (
    SCHEMA_VERSION,
    Connection,
    ContractError,
    Engine,
    SecretRef,
    SshTunnel,
    Tunnel,
    TunnelKind,
    connections_from_list,
)

MINIMAL = {
    "id": "local-mysql",
    "name": "Local MySQL",
    "engine": "mysql",
    "host": "127.0.0.1",
    "port": 3306,
    "user": "root",
    "environment": "local",
}

FULL = {
    "schema_version": SCHEMA_VERSION,
    "id": "prod-app",
    "name": "Producción App",
    "folder": "Production/Clientes",
    "engine": "postgresql",
    "host": "db.internal",
    "port": 5432,
    "database": "appdb",
    "user": "app",
    "environment": "production",
    "secret_ref": "tdb/prod-app",
    "tunnel": {
        "kind": "ssh",
        "ssh": {
            "host": "bastion.example.com",
            "port": 2222,
            "user": "deploy",
            "jump": "jump1,jump2:2200",
            "identity_file": "~/.ssh/id_ed25519",
        },
    },
}


def err(data, path=""):
    with pytest.raises(ContractError) as exc:
        Connection.from_dict(data, path)
    return exc.value


def mutated(base, **changes):
    data = copy.deepcopy(base)
    data.update(changes)
    return data


def test_minimal_applies_defaults():
    c = Connection.from_dict(MINIMAL)
    assert c.database is None
    assert c.engine is Engine.MYSQL
    assert c.folder == ""
    assert c.secret_ref is None
    assert c.tunnel == Tunnel()
    assert c.tunnel.kind is TunnelKind.NONE


@pytest.mark.parametrize("data", [MINIMAL, FULL])
def test_round_trip(data):
    c = Connection.from_dict(data)
    assert Connection.from_dict(c.to_dict()) == c


def test_full_parses_nested():
    c = Connection.from_dict(FULL)
    assert c.secret_ref == SecretRef("tdb/prod-app")
    assert c.tunnel.ssh == SshTunnel(
        host="bastion.example.com",
        port=2222,
        user="deploy",
        jump="jump1,jump2:2200",
        identity_file="~/.ssh/id_ed25519",
    )


def test_ssh_port_defaults_to_22():
    data = mutated(MINIMAL, tunnel={"kind": "ssh", "ssh": {"host": "bastion"}})
    assert Connection.from_dict(data).tunnel.ssh.port == 22


def test_proxy_tunnel():
    data = mutated(MINIMAL, tunnel={"kind": "proxy", "proxy": {"host": "p.local", "port": 1080}})
    c = Connection.from_dict(data)
    assert c.tunnel.kind is TunnelKind.PROXY
    assert Connection.from_dict(c.to_dict()) == c


MONGO = mutated(MINIMAL, id="local-mongo", engine="mongodb", port=27017, user="admin")


def test_mongodb_engine_round_trip():
    c = Connection.from_dict(MONGO)
    assert c.engine is Engine.MONGODB
    assert c.engine.value == "mongodb"
    assert Connection.from_dict(c.to_dict()) == c


def test_mongodb_with_ssh_tunnel_and_database():
    data = mutated(MONGO, database="admin", tunnel={"kind": "ssh", "ssh": {"host": "bastion"}})
    c = Connection.from_dict(data)
    assert c.database == "admin"
    assert c.tunnel.ssh.port == 22
    assert Connection.from_dict(c.to_dict()) == c


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"port": 0}, "port"),
        ({"port": 65536}, "port"),
        ({"host": "-oProxyCommand=x"}, "host"),
        ({"uri": "mongodb://u:p@h/db"}, "uri"),
        ({"password": "x"}, "password"),
        ({"engine": "MongoDB"}, "engine"),
    ],
)
def test_mongodb_invalid_reports_exact_path(changes, path):
    assert err(mutated(MONGO, **changes)).path == path


def test_is_immutable():
    c = Connection.from_dict(MINIMAL)
    with pytest.raises(dataclasses.FrozenInstanceError):
        c.port = 1  # type: ignore[misc]


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"id": "Mayúscula"}, "id"),
        ({"id": ""}, "id"),
        ({"name": ""}, "name"),
        ({"engine": "oracle"}, "engine"),
        ({"engine": 3}, "engine"),
        ({"host": "con espacio"}, "host"),
        ({"host": "-oProxyCommand=x"}, "host"),
        ({"port": 0}, "port"),
        ({"port": 70000}, "port"),
        ({"port": "3306"}, "port"),
        ({"port": True}, "port"),
        ({"user": ""}, "user"),
        ({"environment": "Prod!"}, "environment"),
        ({"folder": 5}, "folder"),
        ({"database": ""}, "database"),
        ({"database": 7}, "database"),
        ({"database": "a\nb"}, "database"),
        ({"secret_ref": "abc"}, "secret_ref"),
        ({"secret_ref": "tdb/"}, "secret_ref"),
        ({"schema_version": 1}, "schema_version"),
        ({"schema_version": 2}, "schema_version"),
        ({"schema_version": 3}, "schema_version"),
        ({"schema_version": 4}, "schema_version"),
        ({"schema_version": 5}, "schema_version"),
        ({"schema_version": 6}, "schema_version"),
        ({"schema_version": 8}, "schema_version"),
        ({"schema_version": True}, "schema_version"),
        ({"schema_version": 1.0}, "schema_version"),
        ({"extra": 1}, "extra"),
        ({"name": "a\nb"}, "name"),
    ],
)
def test_invalid_field_reports_exact_path(changes, path):
    assert err(mutated(MINIMAL, **changes)).path == path


@pytest.mark.parametrize("key", ["id", "name", "engine", "host", "port", "user", "environment"])
def test_missing_required_field(key):
    data = copy.deepcopy(MINIMAL)
    del data[key]
    e = err(data)
    assert e.path == key
    assert "requerido" in e.message


@pytest.mark.parametrize("key", ["password", "Password", "passwd", "pwd", "passphrase"])
def test_password_keys_rejected_at_any_level(key):
    top = err(mutated(MINIMAL, **{key: "x"}))
    assert top.path == key
    assert "contraseñas" in top.message
    nested = err(mutated(MINIMAL, tunnel={"kind": "ssh", "ssh": {"host": "b", key: "x"}}))
    assert nested.path == f"tunnel.ssh.{key}"
    assert "contraseñas" in nested.message


@pytest.mark.parametrize(
    ("tunnel", "path"),
    [
        ({"kind": "ssh"}, "tunnel.ssh"),
        ({"kind": "none", "ssh": {"host": "b"}}, "tunnel.ssh"),
        ({"kind": "ssh", "ssh": {"host": "b"}, "proxy": {"host": "p", "port": 1}}, "tunnel.proxy"),
        ({"kind": "proxy"}, "tunnel.proxy"),
        ({"kind": "wireguard"}, "tunnel.kind"),
        ({"ssh": {"host": "b"}}, "tunnel.kind"),
        ({"kind": "ssh", "ssh": {"host": "-oProxyCommand=x"}}, "tunnel.ssh.host"),
        ({"kind": "ssh", "ssh": {"host": "b", "user": "-l"}}, "tunnel.ssh.user"),
        ({"kind": "ssh", "ssh": {"host": "b", "jump": "-J x"}}, "tunnel.ssh.jump"),
        ({"kind": "ssh", "ssh": {"host": "b", "identity_file": "-i"}}, "tunnel.ssh.identity_file"),
        ({"kind": "ssh", "ssh": {"host": "b", "port": 99999}}, "tunnel.ssh.port"),
        ({"kind": "proxy", "proxy": {"host": "p"}}, "tunnel.proxy.port"),
    ],
)
def test_tunnel_rules(tunnel, path):
    assert err(mutated(MINIMAL, tunnel=tunnel)).path == path


def test_non_mapping_rejected():
    assert err("texto").path == ""
    assert err(None, "connections[2]").path == "connections[2]"


def test_connections_list_reports_index():
    bad = mutated(MINIMAL, port=0)
    with pytest.raises(ContractError) as exc:
        connections_from_list([MINIMAL, MINIMAL, bad])
    assert exc.value.path == "connections[2].port"


def test_connections_list_requires_list():
    with pytest.raises(ContractError):
        connections_from_list(MINIMAL)


def test_error_message_includes_path():
    assert str(err(mutated(MINIMAL, port=0))).startswith("port: ")
