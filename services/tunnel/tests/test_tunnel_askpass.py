# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de passphrase: helper 0700, entorno, redacción de stderr y puertos.
# ruff: noqa: S603
import os
import stat

import pytest
from tdb_tunnel import SshTunnelProcess, TunnelError, askpass, askpass_env
from tdb_tunnel.ports import port_busy
from tdb_tunnel.redact import redact
from tunnel_fakes import PASSPHRASE, FakeProc, Spawner, make_conn


def test_helper_permisos_y_contenido(tmp_path):
    helper = askpass.create_helper(tmp_path)
    assert stat.S_IMODE(helper.stat().st_mode) == 0o700
    assert stat.S_IMODE(helper.parent.stat().st_mode) == 0o700
    text = helper.read_text()
    assert PASSPHRASE not in text
    assert "$TDB_SSH_PASSPHRASE" in text
    askpass.remove_helper(helper)
    assert not helper.parent.exists()


def test_helper_ejecutable_responde_solo_a_passphrase(tmp_path):
    import subprocess

    helper = askpass.create_helper(tmp_path)
    env = {"TDB_SSH_PASSPHRASE": PASSPHRASE, "PATH": os.environ["PATH"]}
    ok = subprocess.run(
        [str(helper), "Enter passphrase for key 'k':"], env=env, capture_output=True
    )
    bad = subprocess.run([str(helper), "user@host's password:"], env=env, capture_output=True)
    assert ok.stdout == PASSPHRASE.encode()
    assert bad.returncode != 0 and bad.stdout == b""
    askpass.remove_helper(helper)


def test_askpass_env():
    env = askpass_env(PASSPHRASE, "/x/askpass.sh", {"PATH": "/bin"})
    assert env["SSH_ASKPASS"] == "/x/askpass.sh"
    assert env["SSH_ASKPASS_REQUIRE"] == "force"
    assert env["DISPLAY"]
    assert env["TDB_SSH_PASSPHRASE"] == PASSPHRASE
    assert env["PATH"] == "/bin"


def test_askpass_env_respeta_display_existente():
    assert askpass_env("p", "/h", {"DISPLAY": ":7"})["DISPLAY"] == ":7"


@pytest.mark.parametrize("bad", ["a\nb", "a\rb", "a\0b"])
def test_passphrase_con_saltos_rechazada(bad):
    with pytest.raises(TunnelError):
        askpass_env(bad, "/h")
    with pytest.raises(TunnelError):
        SshTunnelProcess(make_conn(), bad)


def test_passphrase_no_en_argv_repr_ni_helper(tmp_path):
    spawner = Spawner(FakeProc())
    t = SshTunnelProcess(
        make_conn(user="u"),
        PASSPHRASE,
        spawn=spawner,
        port_finder=lambda: 5555,
        probe=lambda h, p: True,
        helper_dir=tmp_path,
    )
    t.open()
    argv, env = spawner.calls[0]
    assert not any(PASSPHRASE in part for part in argv)
    assert env is not None and env["TDB_SSH_PASSPHRASE"] == PASSPHRASE
    assert PASSPHRASE not in repr(t) and PASSPHRASE not in str(vars(t).get("_conn"))
    helper = next(tmp_path.glob("*/askpass.sh"))
    assert PASSPHRASE not in helper.read_text()
    t.close()
    assert not list(tmp_path.iterdir())


def test_sin_passphrase_hereda_entorno():
    spawner = Spawner(FakeProc())
    SshTunnelProcess(
        make_conn(), spawn=spawner, port_finder=lambda: 1, probe=lambda h, p: True
    ).open()
    assert spawner.calls[0][1] is None
    assert "BatchMode=yes" in spawner.calls[0][0]


def test_redact_quita_secreto_y_limita():
    assert "***" in redact(f"error con {PASSPHRASE} fin", [PASSPHRASE])
    assert PASSPHRASE not in redact(f"error con {PASSPHRASE} fin", [PASSPHRASE])
    out = redact("x" * 5000, limit=100)
    assert len(out) <= 103 and out.startswith("...")
    assert redact("a\x00b\x1b[31m") == "a?b?[31m"
    assert redact("hola", [None, ""]) == "hola"


@pytest.mark.parametrize(
    "text,busy",
    [
        ("bind [127.0.0.1]:5555: Address already in use", True),
        ("Could not request local forwarding.", True),
        ("channel_setup_fwd_listener_tcpip: cannot listen to port: 5555", True),
        ("Permission denied (publickey).", False),
        ("", False),
    ],
)
def test_port_busy(text, busy):
    assert port_busy(text) is busy
