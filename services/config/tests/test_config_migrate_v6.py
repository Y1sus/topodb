# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de la migración v5 -> v6 de connections.toml (tls, auth_source, proxy con credenciales).
import copy
import tomllib
from pathlib import Path

import pytest
from tdb_config import MIGRATIONS, ConfigError, dumps, load, loads, migrate, save
from tdb_contracts import SCHEMA_VERSION, Engine, TlsMode

VALID_DIR = Path(__file__).parent.parent / "evals" / "valid"
LEGACY_V5 = sorted(VALID_DIR.glob("legacy_v5_*.toml"))
LEGACY_ALL = sorted(VALID_DIR.glob("legacy_v[12345]_*.toml"))
STAMPED = VALID_DIR / "legacy_v5_stamped.toml"


def raw(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def test_version_y_registro():
    assert SCHEMA_VERSION == 6
    assert sorted(MIGRATIONS) == [1, 2, 3, 4, 5]
    assert [p.name for p in LEGACY_V5] == [
        "legacy_v5_empty.toml",
        "legacy_v5_header_only.toml",
        "legacy_v5_stamped.toml",
    ]


@pytest.mark.parametrize("fixture", LEGACY_ALL, ids=lambda p: p.name)
def test_legacy_se_guarda_como_v6_estable(fixture, tmp_path):
    cfg = load(fixture)
    p = tmp_path / "connections.toml"
    save(p, cfg)
    first = p.read_text()
    assert tomllib.loads(first)["schema_version"] == 6
    assert first.count("schema_version") == 1
    assert load(p) == cfg and dumps(cfg) == first


def test_migracion_v5_estampada_sube_cada_entrada():
    out = migrate(raw(STAMPED))
    entries = out["connections"] + out["environments"]
    assert out["schema_version"] == 6 and len(entries) == 6
    assert all(e["schema_version"] == 6 for e in entries)


@pytest.mark.parametrize("fixture", LEGACY_V5, ids=lambda p: p.name)
def test_migracion_v5_no_inventa_campos_y_es_idempotente(fixture):
    data = raw(fixture)
    before = copy.deepcopy(data)
    once = migrate(data)
    assert data == before and migrate(once) == once
    for key in ("connections", "environments"):
        for new, old in zip(once.get(key, []), data.get(key, []), strict=True):
            assert {k: v for k, v in new.items() if k != "schema_version"} == {
                k: v for k, v in old.items() if k != "schema_version"
            }


def test_conexiones_v5_cargan_con_valores_por_defecto():
    cfg = load(VALID_DIR / "legacy_v5_header_only.toml")
    assert all(c.tls.mode is TlsMode.DISABLED and c.auth_source is None for c in cfg.connections)
    assert "tls" not in dumps(cfg) and "auth_source" not in dumps(cfg)


def test_entrada_v5_en_archivo_v6_es_error():
    text = STAMPED.read_text().replace("schema_version = 5", "schema_version = 6", 1)
    with pytest.raises(ConfigError) as info:
        loads(text)
    assert info.value.path == "environments[0].schema_version"


def test_tls_ida_y_vuelta_por_archivo(tmp_path):
    cfg = load(VALID_DIR / "tls.toml")
    assert [c.tls.mode for c in cfg.connections] == [
        TlsMode.VERIFY_FULL,
        TlsMode.VERIFY_CA,
        TlsMode.REQUIRED,
    ]
    p = tmp_path / "connections.toml"
    save(p, cfg)
    assert load(p) == cfg and dumps(load(p)) == dumps(cfg)


def test_auth_source_y_proxy_con_credenciales_ida_y_vuelta(tmp_path):
    mongo = load(VALID_DIR / "mongodb_auth_source.toml")
    assert [(c.engine, c.auth_source) for c in mongo.connections] == [
        (Engine.MONGODB, "admin"),
        (Engine.MONGODB, "$external"),
    ]
    proxy = load(VALID_DIR / "proxy_auth.toml")
    spec = proxy.connections[0].tunnel.proxy
    assert (spec.user, spec.secret_ref.ref) == ("socks_user", "tdb/maria-socks-proxy")
    for cfg in (mongo, proxy):
        p = tmp_path / "c.toml"
        save(p, cfg)
        assert load(p) == cfg


def test_contrasena_de_proxy_no_llega_al_archivo(tmp_path):
    p = tmp_path / "c.toml"
    save(p, load(VALID_DIR / "proxy_auth.toml"))
    assert "password" not in p.read_text().lower()


def test_error_de_tls_lleva_linea_y_ruta():
    text = (VALID_DIR / "tls.toml").read_text().replace('"verify_ca"', '"ssl"')
    with pytest.raises(ConfigError) as info:
        loads(text)
    assert info.value.path == "connections[1].tls.mode"
    assert text.split("\n")[info.value.line - 1].startswith("mode = ")


def test_version_7_es_futura():
    with pytest.raises(ConfigError, match="más nueva") as info:
        loads("# c\nschema_version = 7\n")
    assert (info.value.path, info.value.line) == ("schema_version", 2)
