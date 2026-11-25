# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la migración v2 -> v3 de connections.toml y de la cadena v1 -> v3.
import copy
import tomllib
from pathlib import Path

import pytest
from tdb_config import MIGRATIONS, ConfigError, dumps, load, loads, migrate, save
from tdb_contracts import SCHEMA_VERSION

VALID_DIR = Path(__file__).parent.parent / "evals" / "valid"
LEGACY_V2 = sorted(VALID_DIR.glob("legacy_v2_*.toml"))
STAMPED = VALID_DIR / "legacy_v2_stamped.toml"


def raw(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def test_hay_fixtures_v2_y_registro():
    assert len(LEGACY_V2) >= 3
    assert SCHEMA_VERSION >= 4
    assert sorted(MIGRATIONS) == list(range(1, SCHEMA_VERSION))


@pytest.mark.parametrize("fixture", LEGACY_V2, ids=lambda p: p.name)
def test_legacy_v2_se_lee(fixture):
    cfg = load(fixture)
    assert len(cfg.connections) == len(raw(fixture).get("connections", []))


def test_legacy_v2_conserva_database():
    cfg = load(STAMPED)
    assert [c.database for c in cfg.connections] == ["app_dev", "Ventas 2024", None]
    assert [c.id for c in cfg.connections] == ["local-pg", "prod-my", "prod-maria"]
    assert cfg.environments[1].policy == "strict"


@pytest.mark.parametrize("fixture", LEGACY_V2, ids=lambda p: p.name)
def test_legacy_v2_se_guarda_como_v3_estable(fixture, tmp_path):
    cfg = load(fixture)
    p = tmp_path / "connections.toml"
    save(p, cfg)
    first = p.read_text()
    data = tomllib.loads(first)
    assert data["schema_version"] == SCHEMA_VERSION
    assert all("schema_version" not in e for e in data.get("connections", []))
    assert all("schema_version" not in e for e in data.get("environments", []))
    assert load(p) == cfg
    save(p, load(p))
    assert p.read_text() == first == dumps(cfg)


def test_migracion_v2_estampada_sube_cada_entrada():
    out = migrate(raw(STAMPED))
    assert out["schema_version"] == SCHEMA_VERSION
    entries = out["connections"] + out["environments"]
    assert len(entries) == 5
    assert all(e["schema_version"] == SCHEMA_VERSION for e in entries)


def test_migracion_v2_no_inventa_nada():
    data = raw(VALID_DIR / "legacy_v2_header_only.toml")
    out = migrate(data)
    assert out["schema_version"] == SCHEMA_VERSION
    assert out["connections"] == data["connections"]
    assert out["environments"] == data["environments"]
    assert all("schema_version" not in e for e in out["connections"])


def test_migracion_v2_no_muta_y_es_idempotente():
    data = raw(STAMPED)
    before = copy.deepcopy(data)
    once = migrate(data)
    assert data == before
    assert migrate(once) == once


def test_cadena_v1_a_v3_estampada():
    data = raw(VALID_DIR / "legacy_v1_stamped.toml")
    out = migrate(data)
    assert out["schema_version"] == SCHEMA_VERSION
    entries = out["connections"] + out["environments"]
    assert len(entries) == 6
    assert all(e["schema_version"] == SCHEMA_VERSION for e in entries)


def test_cadena_v1_a_v3_se_lee_y_se_guarda_v3(tmp_path):
    cfg = load(VALID_DIR / "legacy_v1_stamped.toml")
    p = tmp_path / "connections.toml"
    save(p, cfg)
    assert tomllib.loads(p.read_text())["schema_version"] == SCHEMA_VERSION


def test_archivo_v3_con_entradas_estampadas_v3_se_lee():
    text = STAMPED.read_text().replace("schema_version = 2", "schema_version = 3")
    assert loads(text) == load(STAMPED)


def test_entrada_v2_en_archivo_v3_es_error_con_linea():
    lines = STAMPED.read_text().replace("schema_version = 2", "schema_version = 3").split("\n")
    first_entry = next(i for i, ln in enumerate(lines) if ln == "[[environments]]") + 1
    lines[first_entry] = "schema_version = 2"
    with pytest.raises(ConfigError) as info:
        loads("\n".join(lines))
    assert (info.value.path, info.value.line) == ("environments[0].schema_version", first_entry + 1)


def test_entrada_v3_en_archivo_v2_es_error():
    text = STAMPED.read_text().replace(
        "schema_version = 2\n\n[[environments]]\nschema_version = 2",
        "schema_version = 2\n\n[[environments]]\nschema_version = 3",
        1,
    )
    with pytest.raises(ConfigError) as info:
        loads(text)
    assert info.value.path == "environments[0].schema_version"


def test_version_7_es_futura():
    with pytest.raises(ConfigError, match="más nueva") as info:
        loads("schema_version = 7\n")
    assert (info.value.path, info.value.line) == ("schema_version", 1)
