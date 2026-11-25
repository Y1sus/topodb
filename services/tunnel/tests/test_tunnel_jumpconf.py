# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ssh_config temporal de saltos: forma del texto, permisos y resolución real con `ssh -G` (sin red).
import os
import shutil
import stat
import subprocess

import pytest
from tdb_tunnel import TunnelError
from tdb_tunnel.jumpconf import build_jump_config, jump_aliases, remove_config, write_config
from tunnel_fakes import make_conn

HAS_SSH = shutil.which("ssh") is not None


def conn(**ssh):
    return make_conn(**ssh)


def test_sin_jump_no_hay_alias():
    assert jump_aliases(conn()) == []
    assert jump_aliases(make_conn("proxy")) == []
    assert jump_aliases(make_conn("none")) == []


def test_un_bloque_por_salto_con_identity_y_accept_new():
    text = build_jump_config(conn(jump="u@j1:2200,j2", identity_file="~/.ssh/id"))
    assert text.count("Host tdb-j") == 2
    assert text.count('IdentityFile "~/.ssh/id"') == 2
    assert text.count("StrictHostKeyChecking accept-new") == 2
    assert "  User u\n" in text and text.count("User ") == 1
    assert "  HostName j1\n  Port 2200\n" in text
    assert text.count("BatchMode yes") == 2


def test_con_passphrase_no_hay_batchmode():
    assert "BatchMode" not in build_jump_config(conn(jump="j"), has_passphrase=True)


def test_sin_identity_no_hay_identityfile():
    assert "IdentityFile" not in build_jump_config(conn(jump="j"))


def test_ipv6_vive_en_hostname_sin_corchetes():
    text = build_jump_config(conn(jump="deploy@[2001:db8::2]:2200"))
    assert "  HostName 2001:db8::2\n  Port 2200\n  User deploy\n" in text


def test_include_global_tras_match_all():
    lines = build_jump_config(conn(jump="j")).splitlines()
    assert lines[-3:] == ["Match all", "Include ~/.ssh/config", "Include /etc/ssh/ssh_config"]


def test_porcentaje_de_la_llave_se_escapa():
    assert 'IdentityFile "k%%h"' in build_jump_config(conn(jump="j", identity_file="k%h"))


@pytest.mark.parametrize("key", ['k"x', "k\\x", "k\x01x", "k\x7fx"])
def test_llave_con_comillas_barra_o_control_falla_cerrado(key):
    with pytest.raises(TunnelError, match="identity_file"):
        build_jump_config(conn(jump="j", identity_file=key))


@pytest.mark.parametrize("key", ["k;id", "k$(id)", "k`id`", "k|x", "k&x", "k'q", "k#x", "k{a,b}"])
def test_metacaracteres_de_shell_van_entre_comillas_sin_lineas_extra(key):
    text = build_jump_config(conn(jump="j", identity_file=key))
    ident = [ln for ln in text.splitlines() if "IdentityFile" in ln]
    assert ident == [f'  IdentityFile "{key}"']
    assert len(text.splitlines()) == 12


def test_archivo_0600_en_directorio_0700_y_se_borra(tmp_path):
    path = write_config("Host x\n", tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert path.read_text() == "Host x\n"
    remove_config(path)
    assert not path.parent.exists()
    remove_config(None)


@pytest.mark.skipif(not HAS_SSH, reason="requiere ssh instalado")
def test_ssh_resuelve_alias_con_identity_accept_new_y_ipv6(tmp_path):
    cfg = write_config(
        build_jump_config(
            conn(jump="u@[2001:db8::2]:2200,j2", identity_file="~/k;$(id)"), includes=()
        ),
        tmp_path,
    )
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"]}

    def resolve(alias):
        out = subprocess.run(  # noqa: S603
            ["ssh", "-G", "-F", str(cfg), alias],  # noqa: S607
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=True,
        ).stdout
        return {ln.split()[0]: ln.split(None, 1)[1] for ln in out.splitlines() if " " in ln}

    j0, j1 = resolve("tdb-j0"), resolve("tdb-j1")
    assert (j0["hostname"], j0["port"], j0["user"]) == ("2001:db8::2", "2200", "u")
    assert j0["stricthostkeychecking"] == "accept-new" and j0["batchmode"] == "yes"
    assert j0["identityfile"] == "~/k;$(id)"
    assert (j1["hostname"], j1["port"]) == ("j2", "22")
    assert j1["stricthostkeychecking"] == "accept-new"
    assert j1["identityfile"] == "~/k;$(id)"


def test_tdb_ssh_config_reemplaza_los_include_estandar():
    from tdb_tunnel.jumpconf import user_configs

    assert user_configs({}) == ("~/.ssh/config", "/etc/ssh/ssh_config")
    assert user_configs({"TDB_SSH_CONFIG": "/work/ssh_config"}) == ("/work/ssh_config",)
    text = build_jump_config(conn(jump="j"), includes=user_configs({"TDB_SSH_CONFIG": "/w/c"}))
    assert text.splitlines()[-2:] == ["Match all", 'Include "/w/c"']
    with pytest.raises(TunnelError, match="TDB_SSH_CONFIG"):
        build_jump_config(conn(jump="j"), includes=['/w/c"\nHost x'])
