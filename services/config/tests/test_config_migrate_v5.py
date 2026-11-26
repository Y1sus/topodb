# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la migración v4 -> v5 (Engine.MONGODB) y de la cadena hasta la vigente.
import copy
import tomllib
from pathlib import Path

import pytest
from tdb_config import MIGRATIONS, ConfigError, dumps, load, loads, migrate, save
from tdb_contracts import SCHEMA_VERSION, Engine

VALID_DIR = Path(__file__).parent.parent / "evals" / "valid"
LEGACY_V4 = sorted(VALID_DIR.glob("legacy_v4_*.toml"))
LEGACY_ALL = sorted(VALID_DIR.glob("legacy_v[1234]_*.toml"))
STAMPED = VALID_DIR / "legacy_v4_stamped.toml"
MONGO = VALID_DIR / "mongodb.toml"


def raw(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def test_fixtures_v4_y_registro():
    assert [p.name for p in LEGACY_V4] == [
        "legacy_v4_empty.toml",
        "legacy_v4_header_only.toml",
        "legacy_v4_stamped.toml",
    ]
    assert sorted(MIGRATIONS) == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("fixture", LEGACY_ALL, ids=lambda p: p.name)
def test_legacy_se_guarda_en_la_version_vigente_estable(fixture, tmp_path):
    cfg = load(fixture)
    p = tmp_path / "connections.toml"
    save(p, cfg)
    first = p.read_text()
    assert tomllib.loads(first)["schema_version"] == SCHEMA_VERSION
    assert "schema_version" not in first.split("\n", 1)[1].replace(
        f"schema_version = {SCHEMA_VERSION}", ""
    )
    assert load(p) == cfg
    assert dumps(cfg) == first


def test_migracion_v4_estampada_sube_cada_entrada():
    out = migrate(raw(STAMPED))
    assert out["schema_version"] == SCHEMA_VERSION
    entries = out["connections"] + out["environments"]
    assert len(entries) == 5
    assert all(e["schema_version"] == SCHEMA_VERSION for e in entries)


def test_migracion_v4_no_inventa_nada():
    data = raw(VALID_DIR / "legacy_v4_header_only.toml")
    out = migrate(data)
    assert out["schema_version"] == SCHEMA_VERSION
    assert out["connections"] == data["connections"]
    assert out["environments"] == data["environments"]
    assert migrate(raw(VALID_DIR / "legacy_v4_empty.toml")) == {"schema_version": SCHEMA_VERSION}


@pytest.mark.parametrize("fixture", LEGACY_V4, ids=lambda p: p.name)
def test_migracion_v4_no_muta_y_es_idempotente(fixture):
    data = raw(fixture)
    before = copy.deepcopy(data)
    once = migrate(data)
    assert data == before
    assert migrate(once) == once


def test_estampadas_v4_y_v5_equivalen():
    v5 = STAMPED.read_text().replace("schema_version = 4", "schema_version = 5")
    assert loads(v5) == load(STAMPED)


def test_mongodb_ida_y_vuelta(tmp_path):
    cfg = load(MONGO)
    assert [c.engine for c in cfg.connections] == [Engine.MONGODB, Engine.MONGODB]
    assert cfg.connections[0].port == 27017
    assert cfg.connections[1].tunnel.ssh.host == "bastion.example.com"
    p = tmp_path / "connections.toml"
    save(p, cfg)
    assert load(p) == cfg
    assert dumps(load(p)) == dumps(cfg)


def test_mongodb_en_archivo_v4_se_acepta_al_migrar():
    # v4 no tenía el motor, pero la migración no valida versiones de motor: se acepta al subir.
    text = MONGO.read_text().replace("schema_version = 5", "schema_version = 4", 1)
    assert loads(text) == load(MONGO)


def test_entrada_v4_en_archivo_v5_es_error():
    text = STAMPED.read_text().replace("schema_version = 4", "schema_version = 5", 1)
    with pytest.raises(ConfigError) as info:
        loads(text)
    assert info.value.path == "environments[0].schema_version"


def test_version_8_es_futura():
    with pytest.raises(ConfigError, match="más nueva") as info:
        loads("# c\nschema_version = 8\n")
    assert (info.value.path, info.value.line) == ("schema_version", 2)
