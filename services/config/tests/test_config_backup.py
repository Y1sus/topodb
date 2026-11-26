# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la copia .bak por proceso y de la detección de cambios externos (ConfigChanged).
import multiprocessing as mp
import stat

import pytest
from tdb_config import (
    Config,
    ConfigChanged,
    ConfigError,
    add_connection,
    backup_once,
    fingerprint,
    load,
    save,
    save_policies,
    update,
    update_policies,
)
from tdb_config_samples import conn, env
from tdb_contracts import Policy

FORK = mp.get_context("fork")


def _seed(path):
    save(path, Config(environments=(env(),), connections=(conn("a"),)))


def test_backup_primera_escritura_y_una_sola_vez(tmp_path):
    f = tmp_path / "connections.toml"
    _seed(f)
    original = f.read_bytes()
    update(f, lambda c: add_connection(c, conn("b")), backup=True)
    bak = tmp_path / "connections.toml.bak"
    assert bak.read_bytes() == original and stat.S_IMODE(bak.stat().st_mode) == 0o600
    update(f, lambda c: add_connection(c, conn("c")), backup=True)
    assert bak.read_bytes() == original
    assert not (tmp_path / "connections.toml.bak.1").exists()


def test_backup_de_otra_sesion_se_numera(tmp_path):
    f = tmp_path / "connections.toml"
    _seed(f)
    (tmp_path / "connections.toml.bak").write_text("vieja")
    made = backup_once(f)
    assert made == tmp_path / "connections.toml.bak.1"
    assert (tmp_path / "connections.toml.bak").read_text() == "vieja"
    assert backup_once(f) is None


def test_backup_sin_archivo_y_sin_cambios_invalidos(tmp_path):
    assert backup_once(tmp_path / "connections.toml") is None
    f = tmp_path / "otro.toml"
    _seed(f)
    with pytest.raises(ConfigError):
        update(f, lambda c: add_connection(c, conn("a")), backup=True)
    assert not (tmp_path / "otro.toml.bak").exists() and len(load(f).connections) == 1


def test_backup_en_politicas(tmp_path):
    f = tmp_path / "policies.toml"
    save_policies(f, {"p": Policy(name="p")})
    update_policies(f, lambda p: {**p, "q": Policy(name="q")}, backup=True)
    assert (tmp_path / "policies.toml.bak").exists()


def test_fingerprint_cambia_con_el_contenido(tmp_path):
    f = tmp_path / "connections.toml"
    assert fingerprint(f) == fingerprint(f)
    before = fingerprint(f)
    _seed(f)
    assert fingerprint(f) != before


def _external_edit(path):
    update(path, lambda c: add_connection(c, conn("externa")))


def test_cambio_externo_de_otro_proceso_no_escribe(tmp_path):
    f = tmp_path / "connections.toml"
    _seed(f)
    fp = fingerprint(f)
    p = FORK.Process(target=_external_edit, args=(f,))
    p.start()
    p.join(10)
    assert p.exitcode == 0
    mine = f.read_bytes()
    with pytest.raises(ConfigChanged, match="cambió en disco"):
        update(f, lambda c: add_connection(c, conn("mia")), expected=fp)
    assert f.read_bytes() == mine
    assert isinstance(ConfigChanged("f", None, "", "m"), ConfigError)
    update(f, lambda c: add_connection(c, conn("mia")), expected=fingerprint(f))
    assert {c.id for c in load(f).connections} == {"a", "externa", "mia"}


def test_cambio_externo_en_politicas(tmp_path):
    f = tmp_path / "policies.toml"
    save_policies(f, {"p": Policy(name="p")})
    fp = fingerprint(f)
    save_policies(f, {"p": Policy(name="p", read_only=True)})
    with pytest.raises(ConfigChanged):
        update_policies(f, lambda p: p, expected=fp)
