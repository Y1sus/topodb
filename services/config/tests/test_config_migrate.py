# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del mecanismo de migraciones de esquema.
import pytest
from tdb_config import MIGRATIONS, ConfigError, loads, migrate
from tdb_contracts import SCHEMA_VERSION


def test_v1_sin_pasos():
    assert migrate({"schema_version": 1, "x": 1}, current=1) == {"schema_version": 1, "x": 1}


def test_version_ausente_se_asume_1():
    assert migrate({"connections": []}, current=1) == {"connections": [], "schema_version": 1}


def test_version_futura():
    with pytest.raises(ConfigError, match="más nueva") as info:
        migrate({"schema_version": SCHEMA_VERSION + 1})
    assert info.value.path == "schema_version"


def test_version_no_entera():
    for bad in ("1", 1.0, True, None):
        with pytest.raises(ConfigError, match="entero"):
            migrate({"schema_version": bad})


def test_migracion_falsa_v0_a_v1():
    def v0_to_v1(d):
        d = dict(d)
        d["connections"] = [{"id": c["id"], "environment": c["env"]} for c in d["connections"]]
        return d

    data = {"schema_version": 0, "connections": [{"id": "a", "env": "dev"}]}
    out = migrate(data, {0: v0_to_v1}, current=1)
    assert out["schema_version"] == 1
    assert out["connections"] == [{"id": "a", "environment": "dev"}]
    assert data["schema_version"] == 0


def test_cadena_de_migraciones():
    steps = {
        0: lambda d: {**d, "a": 1},
        1: lambda d: {**d, "b": 2},
    }
    assert migrate({"schema_version": 0}, steps, current=2) == {
        "schema_version": 2,
        "a": 1,
        "b": 2,
    }


def test_falta_paso():
    with pytest.raises(ConfigError, match="sin migración desde la versión 0"):
        migrate({"schema_version": 0}, {}, current=1)


def test_load_usa_el_registro(monkeypatch):
    def v0_to_v1(d):
        return {k: v for k, v in d.items() if k != "legacy"}

    monkeypatch.setitem(MIGRATIONS, 0, v0_to_v1)
    cfg = loads("schema_version = 0\nlegacy = 1\n")
    assert cfg.connections == ()


def test_load_version_futura_apunta_a_la_linea():
    with pytest.raises(ConfigError) as info:
        loads("# c\nschema_version = 7\n")
    assert (info.value.line, info.value.path) == (2, "schema_version")
    assert str(info.value).startswith("connections.toml:2: schema_version: ")
