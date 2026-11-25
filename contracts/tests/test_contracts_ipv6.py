# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# IPv6 literal en hosts y saltos: casos válidos, normalización y endurecimiento contra inyección.
import pytest
from tdb_contracts import Connection, ContractError, JumpHop, parse_jump
from tdb_contracts._validate import normalize_host

BASE = {
    "id": "x",
    "name": "X",
    "engine": "mysql",
    "host": "db",
    "port": 3306,
    "user": "u",
    "environment": "local",
}


def conn(**changes):
    return Connection.from_dict({**BASE, **changes})


def ssh(**fields):
    return {"kind": "ssh", "ssh": {"host": "b", **fields}}


@pytest.mark.parametrize(
    "host", ["::1", "::", "2001:db8::1", "fd00::1", "::ffff:1.2.3.4", "1:2:3:4:5:6:7:8", "FE80::A"]
)
def test_ipv6_valido_en_host(host):
    assert conn(host=host).host == host


@pytest.mark.parametrize("raw", ["[::1]", "[2001:db8::1]"])
def test_corchetes_se_normalizan_y_ida_vuelta_es_estable(raw):
    c = conn(host=raw)
    assert c.host == raw[1:-1]
    assert Connection.from_dict(c.to_dict()) == c


@pytest.mark.parametrize(
    "host",
    [
        "fe80::1%eth0",
        "::1%-oProxyCommand=x",
        "::1%",
        "a]:[",
        "1:2",
        ":::1",
        "::g",
        "[::1",
        "::1]",
        "[]",
        "[db]",
        "[1.2.3.4]",
        "[[::1]]",
        "::1 ",
        " ::1",
        "::1\n",
        "::1;id",
        "::1$(id)",
        "::1`id`",
        "::1@x",
        "-::1",
        "٠::1",
        "a:1",
        "db:3306",
    ],
)
def test_host_invalido(host):
    assert normalize_host(host) is None
    with pytest.raises(ContractError) as exc:
        conn(host=host)
    assert exc.value.path == "host"


def test_ipv6_en_ssh_y_proxy_con_ruta_exacta():
    c = conn(tunnel=ssh(host="2001:db8::1"))
    assert c.tunnel.ssh.host == "2001:db8::1"
    p = conn(tunnel={"kind": "proxy", "proxy": {"host": "[::1]", "port": 1080}})
    assert p.tunnel.proxy.host == "::1"
    with pytest.raises(ContractError) as exc:
        conn(tunnel=ssh(host="fe80::1%eth0"))
    assert exc.value.path == "tunnel.ssh.host"
    with pytest.raises(ContractError) as exc:
        conn(tunnel={"kind": "proxy", "proxy": {"host": "::1%lo", "port": 1}})
    assert exc.value.path == "tunnel.proxy.host"


@pytest.mark.parametrize(
    ("spec", "hops"),
    [
        ("j1", (JumpHop("j1"),)),
        ("j1,j2:2200", (JumpHop("j1"), JumpHop("j2", 2200))),
        ("u@j", (JumpHop("j", 22, "u"),)),
        ("[::1]", (JumpHop("::1"),)),
        ("deploy@[2001:db8::2]:2200", (JumpHop("2001:db8::2", 2200, "deploy"),)),
        ("1.2.3.4:65535", (JumpHop("1.2.3.4", 65535),)),
    ],
)
def test_parse_jump_valido(spec, hops):
    assert parse_jump(spec) == hops
    assert conn(tunnel=ssh(jump=spec)).tunnel.ssh.jump_hops == hops


@pytest.mark.parametrize(
    "spec",
    [
        "::1",
        "2001:db8::1:22",
        "a,,b",
        ",a",
        "a,",
        "a:",
        "a:0",
        "a:65536",
        "a:x",
        "a:1:2",
        "a:٣",
        "[::1]x",
        "[::1]:",
        "[a]:22",
        "[fe80::1%eth0]",
        "u@@h",
        "-J x",
        "-oProxyCommand=x",
        "-l@a",
        "u@-h",
        "a b",
        "a;b",
        "a|b",
        "$(id)",
        "a\nb",
        "@h",
        "u@",
    ],
)
def test_jump_invalido(spec):
    with pytest.raises(ValueError, match="salto|puerto"):
        parse_jump(spec)
    with pytest.raises(ContractError) as exc:
        conn(tunnel=ssh(jump=spec))
    assert exc.value.path == "tunnel.ssh.jump"
