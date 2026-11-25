# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la migración v3 -> v4 de connections.toml y de la cadena v1..v3 -> v4.
import copy
import tomllib
from pathlib import Path

import pytest
from tdb_config import MIGRATIONS, ConfigError, dumps, load, loads, migrate, save
from tdb_contracts import SCHEMA_VERSION

VALID_DIR = Path(__file__).parent.parent / "evals" / "valid"
LEGACY_V3 = sorted(VALID_DIR.glob("legacy_v3_*.toml"))
LEGACY_ALL = sorted(VALID_DIR.glob("legacy_v[1234]_*.toml"))
STAMPED = VALID_DIR / "legacy_v3_stamped.toml"


def raw(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def test_hay_fixtures_v3_y_registro():
    assert [p.name for p in LEGACY_V3] == [
        "legacy_v3_empty.toml",
        "legacy_v3_header_only.toml",
        "legacy_v3_stamped.toml",
    ]
    assert SCHEMA_VERSION >= 4
    assert sorted(MIGRATIONS) == list(range(1, SCHEMA_VERSION))


@pytest.mark.parametrize("fixture", LEGACY_ALL, ids=lambda p: p.name)
def test_legacy_se_lee_y_guarda_como_vigente_estable(fixture, tmp_path):
    cfg = load(fixture)
    assert len(cfg.connections) == len(raw(fixture).get("connections", []))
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


def test_legacy_v3_conserva_los_datos():
    cfg = load(STAMPED)
    assert [c.id for c in cfg.connections] == ["local-pg", "prod-my", "prod-maria"]
    assert [c.database for c in cfg.connections] == ["app_dev", "Ventas 2024", None]
    assert cfg.environments[1].policy == "strict"


def test_migracion_v3_estampada_sube_cada_entrada():
    out = migrate(raw(STAMPED))
    assert out["schema_version"] == SCHEMA_VERSION
    entries = out["connections"] + out["environments"]
    assert len(entries) == 5
    assert all(e["schema_version"] == SCHEMA_VERSION for e in entries)


def test_migracion_v3_no_inventa_nada():
    data = raw(VALID_DIR / "legacy_v3_header_only.toml")
    out = migrate(data)
    assert out["schema_version"] == SCHEMA_VERSION
    assert out["connections"] == data["connections"]
    assert out["environments"] == data["environments"]
    assert all("schema_version" not in e for e in out["connections"])
    assert migrate(raw(VALID_DIR / "legacy_v3_empty.toml")) == {"schema_version": SCHEMA_VERSION}


@pytest.mark.parametrize("fixture", LEGACY_ALL, ids=lambda p: p.name)
def test_migracion_no_muta_y_es_idempotente(fixture):
    data = raw(fixture)
    before = copy.deepcopy(data)
    once = migrate(data)
    assert data == before
    assert migrate(once) == once


@pytest.mark.parametrize("name", ["legacy_v1_stamped", "legacy_v2_stamped"])
def test_cadena_hasta_vigente_estampada(name):
    out = migrate(raw(VALID_DIR / f"{name}.toml"))
    assert out["schema_version"] == SCHEMA_VERSION
    entries = out["connections"] + out["environments"]
    assert entries and all(e["schema_version"] == SCHEMA_VERSION for e in entries)


def test_estampadas_v3_y_v4_equivalen():
    v4 = STAMPED.read_text().replace("schema_version = 3", "schema_version = 4")
    assert loads(v4) == load(STAMPED)


def test_entrada_v3_en_archivo_v4_es_error_con_linea():
    lines = STAMPED.read_text().replace("schema_version = 3", "schema_version = 4").split("\n")
    first_entry = next(i for i, ln in enumerate(lines) if ln == "[[environments]]") + 1
    lines[first_entry] = "schema_version = 3"
    with pytest.raises(ConfigError) as info:
        loads("\n".join(lines))
    assert (info.value.path, info.value.line) == ("environments[0].schema_version", first_entry + 1)


def test_entrada_v4_en_archivo_v3_es_error():
    text = STAMPED.read_text().replace(
        "schema_version = 3\n\n[[environments]]\nschema_version = 3",
        "schema_version = 3\n\n[[environments]]\nschema_version = 4",
        1,
    )
    with pytest.raises(ConfigError) as info:
        loads(text)
    assert info.value.path == "environments[0].schema_version"


def test_version_7_es_futura():
    with pytest.raises(ConfigError, match="más nueva") as info:
        loads("# c\nschema_version = 7\n")
    assert (info.value.path, info.value.line) == ("schema_version", 2)
    assert info.value.file == "connections.toml"
