# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la migración v6 -> v7 de connections.toml (solo re-estampa) y de la versión futura 8.
import copy
import tomllib
from pathlib import Path

import pytest
from tdb_config import MIGRATIONS, ConfigError, load, loads, migrate
from tdb_contracts import SCHEMA_VERSION

VALID_DIR = Path(__file__).parent.parent / "evals" / "valid"
LEGACY_V6 = sorted(VALID_DIR.glob("legacy_v6_*.toml"))
STAMPED = VALID_DIR / "legacy_v6_stamped.toml"


def raw(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def test_version_y_registro():
    assert SCHEMA_VERSION == 7
    assert sorted(MIGRATIONS) == [1, 2, 3, 4, 5, 6]
    assert [p.name for p in LEGACY_V6] == [
        "legacy_v6_empty.toml",
        "legacy_v6_header_only.toml",
        "legacy_v6_stamped.toml",
    ]


def test_migracion_v6_estampada_sube_cada_entrada():
    out = migrate(raw(STAMPED))
    entries = out["connections"] + out["environments"]
    assert out["schema_version"] == 7 and len(entries) == 6
    assert all(e["schema_version"] == 7 for e in entries)


@pytest.mark.parametrize("fixture", LEGACY_V6, ids=lambda p: p.name)
def test_migracion_v6_no_inventa_campos_y_es_idempotente(fixture):
    data = raw(fixture)
    before = copy.deepcopy(data)
    once = migrate(data)
    assert data == before and migrate(once) == once
    for key in ("connections", "environments"):
        for new, old in zip(once.get(key, []), data.get(key, []), strict=True):
            assert {k: v for k, v in new.items() if k != "schema_version"} == {
                k: v for k, v in old.items() if k != "schema_version"
            }
    assert load(fixture) == load(fixture)


def test_entrada_v6_en_archivo_v7_es_error():
    text = STAMPED.read_text().replace("schema_version = 6", "schema_version = 7", 1)
    with pytest.raises(ConfigError) as info:
        loads(text)
    assert info.value.path == "environments[0].schema_version"


def test_version_8_es_futura():
    with pytest.raises(ConfigError, match="más nueva") as info:
        loads("# c\nschema_version = 8\n")
    assert (info.value.path, info.value.line) == ("schema_version", 2)
