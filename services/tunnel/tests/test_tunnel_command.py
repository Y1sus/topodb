# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de build_ssh_command: comando exacto, "--" y ausencia de secretos.
import pytest
from tdb_contracts import Connection
from tdb_tunnel import TunnelError, TunnelNotNeeded, build_ssh_command
from tunnel_fakes import PASSPHRASE, make_conn

BASE = [
    "ssh",
    "-N",
    "-L",
    "127.0.0.1:5555:db.internal:3306",
    "-o",
    "ExitOnForwardFailure=yes",
    "-o",
    "ServerAliveInterval=30",
    "-o",
    "ServerAliveCountMax=3",
    "-o",
    "StrictHostKeyChecking=accept-new",
]


def test_sin_extras():
    cmd = build_ssh_command(make_conn(), 5555)
    assert cmd == [*BASE, "-o", "BatchMode=yes", "--", "bastion.example.com"]


def test_con_passphrase_no_hay_batchmode():
    cmd = build_ssh_command(make_conn(), 5555, has_passphrase=True)
    assert cmd == [*BASE, "--", "bastion.example.com"]
    assert "BatchMode=yes" not in cmd


def test_puerto_ssh():
    cmd = build_ssh_command(make_conn(port=2222), 5555)
    assert ["-p", "2222"] == cmd[cmd.index("-p") : cmd.index("-p") + 2]


def test_puerto_22_se_omite():
    assert "-p" not in build_ssh_command(make_conn(port=22), 5555)


def test_user_jump_identity_orden_exacto():
    conn = make_conn(port=2200, user="deploy", jump="j1,j2:2200", identity_file="~/.ssh/id")
    cmd = build_ssh_command(conn, 6000, ssh_bin="/usr/bin/ssh", config_path="/run/c/ssh_config")
    assert cmd == [
        "/usr/bin/ssh",
        *BASE[1:3],
        "127.0.0.1:6000:db.internal:3306",
        *BASE[4:],
        "-o",
        "BatchMode=yes",
        "-p",
        "2200",
        "-i",
        "~/.ssh/id",
        "-F",
        "/run/c/ssh_config",
        "-J",
        "tdb-j0,tdb-j1",
        "-l",
        "deploy",
        "--",
        "bastion.example.com",
    ]


@pytest.mark.parametrize(
    ("field", "value", "flag", "expected"),
    [
        ("user", "valor", "-l", "valor"),
        ("identity_file", "valor", "-i", "valor"),
        ("jump", "valor", "-J", "tdb-j0"),
        ("jump", "a,u@[::1]:22", "-J", "tdb-j0,tdb-j1"),
    ],
)
def test_cada_opcion_individual(field, value, flag, expected):
    cmd = build_ssh_command(make_conn(**{field: value}), 5555, config_path="/x/ssh_config")
    assert cmd[cmd.index(flag) + 1] == expected
    assert cmd.index(flag) < cmd.index("--")


def test_jump_nunca_viaja_en_argv_y_exige_config():
    conn = make_conn(jump="u@hopa:2201,hopb")
    cmd = build_ssh_command(conn, 5555, config_path="/x/ssh_config")
    assert not any("hopa" in a or "hopb" in a or "2201" in a for a in cmd)
    with pytest.raises(TunnelError, match="config_path"):
        build_ssh_command(conn, 5555)


def test_sin_jump_no_hay_F_ni_J():
    cmd = build_ssh_command(make_conn(), 5555, config_path="/x/ssh_config")
    assert "-F" not in cmd and "-J" not in cmd


def test_doble_guion_justo_antes_del_host():
    cmd = build_ssh_command(make_conn(user="u", jump="j"), 5555, config_path="/x/c")
    assert cmd[-2:] == ["--", "bastion.example.com"]
    assert cmd.count("--") == 1


def test_sin_flag_F_para_respetar_ssh_config():
    assert "-F" not in build_ssh_command(make_conn(), 5555)


def test_ipv6_destino_con_corchetes_en_L():
    data = make_conn().to_dict()
    data["host"] = "fd00::1"
    from tdb_contracts import Connection

    cmd = build_ssh_command(Connection.from_dict(data), 5555)
    assert cmd[cmd.index("-L") + 1] == "127.0.0.1:5555:[fd00::1]:3306"


@pytest.mark.parametrize("host", ["::1", "2001:db8::1", "fd00::53"])
def test_ipv6_destino_ssh_va_sin_corchetes_tras_doble_guion(host):
    cmd = build_ssh_command(make_conn(host=host), 5555)
    assert cmd[-2:] == ["--", host]


@pytest.mark.parametrize("raw", ["::1", "[::1]", "2001:db8::1", "[2001:db8::1]"])
def test_ipv6_de_la_bd_en_L_va_entre_corchetes_una_sola_vez(raw):
    data = make_conn().to_dict()
    data["host"] = raw
    cmd = build_ssh_command(Connection.from_dict(data), 5555)
    bare = raw.strip("[]")
    assert cmd[cmd.index("-L") + 1] == f"127.0.0.1:5555:[{bare}]:3306"


def test_argv_no_contiene_passphrase():
    cmd = build_ssh_command(make_conn(user="u"), 5555, has_passphrase=True)
    assert not any(PASSPHRASE in part for part in cmd)


def test_kind_none():
    with pytest.raises(TunnelNotNeeded):
        build_ssh_command(make_conn("none"), 5555)


def test_kind_proxy_no_usa_ssh():
    with pytest.raises(TunnelError, match="Socks5Tunnel"):
        build_ssh_command(make_conn("proxy"), 5555)


@pytest.mark.parametrize("port", [0, 65536, -1])
def test_puerto_local_invalido(port):
    with pytest.raises(ValueError):
        build_ssh_command(make_conn(), port)


@pytest.mark.parametrize(
    "path",
    [
        "/var/x/a b/c",
        "/var/x/x;id/c",
        "/var/x/$(id)/c",
        "/var/x/`id`/c",
        "/var/x/100%/c",
        "/var/x/a\nb/c",
        "~/c",
        "",
    ],
)
def test_ruta_de_config_insegura_falla_cerrado(path):
    with pytest.raises(TunnelError, match="no seguros"):
        build_ssh_command(make_conn(jump="j"), 5555, config_path=path)


def test_ruta_de_config_normal_es_valida():
    cmd = build_ssh_command(
        make_conn(jump="j"), 5555, config_path="/run/user/1000/tdb-jump-a_b-1/ssh_config"
    )
    assert "/run/user/1000/tdb-jump-a_b-1/ssh_config" in cmd
