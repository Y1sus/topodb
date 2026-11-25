# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de compatibilidad v1 -> v3 y del campo database en connections.toml.
import copy
import tomllib
from pathlib import Path

import pytest
from tdb_config import ConfigError, dumps, load, loads, migrate, save
from tdb_contracts import SCHEMA_VERSION

VALID_DIR = Path(__file__).parent.parent / "evals" / "valid"
LEGACY = sorted(VALID_DIR.glob("legacy_v1_*.toml"))

V1_MIXED = """\
schema_version = 1

[[environments]]
schema_version = 1
name = "develop"
color = "green"
policy = "p"

[[connections]]
schema_version = 1
id = "a"
name = "A"
engine = "mysql"
host = "h"
port = 3306
user = "u"
environment = "develop"

[[connections]]
schema_version = 2
id = "b"
name = "B"
engine = "mysql"
host = "h"
port = 3306
user = "u"
environment = "develop"
"""


def line_of(text: str, needle: str, nth: int = 1) -> int:
    hits = [i for i, ln in enumerate(text.split("\n"), 1) if ln == needle]
    return hits[nth - 1]


def err(text: str) -> ConfigError:
    with pytest.raises(ConfigError) as info:
        loads(text)
    return info.value


def test_hay_fixtures_legacy():
    assert len(LEGACY) >= 3


@pytest.mark.parametrize("fixture", LEGACY, ids=lambda p: p.name)
def test_legacy_v1_se_lee(fixture):
    cfg = load(fixture)
    assert cfg.connections
    assert all(c.database is None for c in cfg.connections)


@pytest.mark.parametrize("fixture", LEGACY, ids=lambda p: p.name)
def test_legacy_v1_se_guarda_como_v3_estable(fixture, tmp_path):
    cfg = load(fixture)
    p = tmp_path / "connections.toml"
    save(p, cfg)
    first = p.read_text()
    data = tomllib.loads(first)
    assert data["schema_version"] == SCHEMA_VERSION
    assert all("schema_version" not in e for e in data["connections"] + data["environments"])
    assert all("database" not in c for c in data["connections"])
    assert load(p) == cfg
    save(p, load(p))
    assert p.read_text() == first == dumps(cfg)


def test_legacy_estampado_migra_cada_entrada():
    data = tomllib.loads((VALID_DIR / "legacy_v1_stamped.toml").read_text())
    out = migrate(data)
    assert out["schema_version"] == SCHEMA_VERSION
    entries = out["connections"] + out["environments"]
    assert len(entries) == 6
    assert all(e["schema_version"] == SCHEMA_VERSION for e in entries)
    assert all("database" not in c for c in out["connections"])


def test_migracion_no_muta_la_entrada():
    data = tomllib.loads((VALID_DIR / "legacy_v1_stamped.toml").read_text())
    before = copy.deepcopy(data)
    migrate(data)
    assert data == before


def test_migracion_idempotente():
    data = tomllib.loads((VALID_DIR / "legacy_v1_stamped.toml").read_text())
    once = migrate(data)
    assert migrate(once) == once


def test_migracion_sin_estampas_no_las_inventa():
    data = tomllib.loads((VALID_DIR / "legacy_v1_header_only.toml").read_text())
    out = migrate(data)
    assert all("schema_version" not in c for c in out["connections"])


def test_entradas_mixtas_error_con_linea():
    e = err(V1_MIXED)
    assert e.path == "connections[1].schema_version"
    assert e.line == line_of(V1_MIXED, "schema_version = 2", 1)
    assert str(e).startswith(f"connections.toml:{e.line}: connections[1].schema_version: ")


def test_entrada_v1_en_archivo_v2_es_error():
    text = V1_MIXED.replace("schema_version = 1\n\n[[env", "schema_version = 2\n\n[[env", 1)
    e = err(text)
    assert e.path == "environments[0].schema_version"
    assert e.line == line_of(text, "schema_version = 1", 1)


def test_entrada_con_version_no_entera():
    text = V1_MIXED.replace('schema_version = 2\nid = "b"', 'schema_version = "1"\nid = "b"')
    assert err(text).path == "connections[1].schema_version"


def test_version_futura_del_archivo():
    e = err("# c\nschema_version = 7\n")
    assert (e.path, e.line) == ("schema_version", 2)
    assert "más nueva" in e.message


def test_v2_con_database():
    cfg = load(VALID_DIR / "v2_database.toml")
    assert [c.database for c in cfg.connections] == ["app_dev", "tdb_test", None]


def test_database_ida_y_vuelta(tmp_path):
    cfg = load(VALID_DIR / "v2_database.toml")
    p = tmp_path / "connections.toml"
    save(p, cfg)
    text = p.read_text()
    assert text.count("database = ") == 2
    assert load(p) == cfg
    assert dumps(load(p)) == text


@pytest.mark.parametrize(
    ("value", "needle"),
    [('""', "vacío"), ("5", "texto"), ("true", "texto"), ("['x']", "texto")],
)
def test_database_invalida(value, needle):
    text = (VALID_DIR / "v2_database.toml").read_text().replace('"app_dev"', value)
    e = err(text)
    assert e.path == "connections[0].database"
    assert e.line == line_of(text, f"database = {value}")
    assert needle in e.message
