# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de guardado atómico, permisos e ida y vuelta.
import os
import stat

import pytest
from tdb_config import LOCK_FILE, ConfigError, load, loads, save
from tdb_config_samples import VALID
from tdb_contracts import SCHEMA_VERSION


def mode(p) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_ida_y_vuelta(tmp_path):
    cfg = loads(VALID)
    p = tmp_path / "connections.toml"
    save(p, cfg)
    assert load(p) == cfg


def test_guardado_estable(tmp_path):
    p = tmp_path / "connections.toml"
    save(p, loads(VALID))
    first = p.read_text()
    save(p, load(p))
    assert p.read_text() == first
    p.write_text(VALID)
    save(p, load(p))
    save(tmp_path / "otro.toml", load(p))
    assert (tmp_path / "otro.toml").read_text() == p.read_text()


def test_config_vacia(tmp_path):
    p = tmp_path / "connections.toml"
    save(p, loads(""))
    assert load(p) == loads("")
    assert p.read_text() == f"schema_version = {SCHEMA_VERSION}\n"


def test_permisos_archivo_y_directorio(tmp_path):
    p = tmp_path / "a" / "tdb" / "connections.toml"
    save(p, loads(VALID))
    assert mode(p) == 0o600
    assert mode(p.parent) == 0o700


def test_permisos_se_corrigen_en_archivo_existente(tmp_path):
    p = tmp_path / "connections.toml"
    p.write_text("schema_version = 1\n")
    p.chmod(0o644)
    save(p, loads(VALID))
    assert mode(p) == 0o600


def test_no_cambia_permisos_de_directorio_existente(tmp_path):
    tmp_path.chmod(0o755)
    save(tmp_path / "connections.toml", loads(VALID))
    assert mode(tmp_path) == 0o755


def test_sin_temporales_tras_guardar(tmp_path):
    save(tmp_path / "connections.toml", loads(VALID))
    assert [f.name for f in tmp_path.iterdir() if f.name != LOCK_FILE] == ["connections.toml"]


def test_fallo_en_replace_conserva_original(tmp_path, monkeypatch):
    p = tmp_path / "connections.toml"
    p.write_text(VALID)

    def boom(*_a, **_k):
        raise OSError(28, "disco lleno")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(ConfigError, match="no se pudo guardar"):
        save(p, loads(""))
    assert p.read_text() == VALID
    assert [f.name for f in tmp_path.iterdir() if f.name != LOCK_FILE] == ["connections.toml"]


def test_fallo_a_mitad_de_escritura_no_deja_archivo(tmp_path, monkeypatch):
    p = tmp_path / "connections.toml"

    def boom(_fd):
        raise OSError(5, "error de E/S")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(ConfigError):
        save(p, loads(VALID))
    assert [f for f in tmp_path.iterdir() if f.name != LOCK_FILE] == []


def test_fallo_a_mitad_conserva_contenido_previo(tmp_path, monkeypatch):
    p = tmp_path / "connections.toml"
    p.write_text(VALID)
    monkeypatch.setattr(os, "fsync", lambda _fd: (_ for _ in ()).throw(OSError(5, "E/S")))
    with pytest.raises(ConfigError):
        save(p, loads(""))
    assert loads(p.read_text()) == loads(VALID)
    assert [f.name for f in tmp_path.iterdir() if f.name != LOCK_FILE] == ["connections.toml"]


def test_config_invalida_no_se_escribe(tmp_path):
    cfg = loads(VALID)
    bad = type(cfg)(environments=(), connections=cfg.connections)
    p = tmp_path / "connections.toml"
    with pytest.raises(ConfigError, match="ambiente inexistente"):
        save(p, bad)
    assert [f for f in tmp_path.iterdir() if f.name != LOCK_FILE] == []


def test_valores_con_caracteres_especiales(tmp_path):
    text = VALID.replace('name = "Dev PG"', 'name = "a\\"b\\\\c#[d]=\\te"')
    cfg = loads(text)
    save(tmp_path / "c.toml", cfg)
    assert load(tmp_path / "c.toml") == cfg
    assert cfg.connections[0].name == 'a"b\\c#[d]=\te'


def test_fallo_no_oserror_limpia_temporal(tmp_path, monkeypatch):
    p = tmp_path / "connections.toml"
    p.write_text(VALID)

    def boom(_fd):
        raise RuntimeError("interrupción")

    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(RuntimeError):
        save(p, loads(""))
    assert p.read_text() == VALID
    assert [f.name for f in tmp_path.iterdir() if f.name != LOCK_FILE] == ["connections.toml"]
