# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Migraciones del formato de connections.toml entre versiones de esquema.
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from tdb_contracts import SCHEMA_VERSION

from tdb_config.errors import ConfigError

Migration = Callable[[dict[str, Any]], dict[str, Any]]

ENTRY_KEYS = ("environments", "connections")


def _restamp(data: dict[str, Any], version: int) -> dict[str, Any]:
    """Re-estampa solo las entradas que ya llevan versión; no inventa campos ni estampas."""
    out = dict(data)
    for key in ENTRY_KEYS:
        items = out.get(key)
        if isinstance(items, list):
            out[key] = [
                {**item, "schema_version": version}
                if isinstance(item, dict) and "schema_version" in item
                else item
                for item in items
            ]
    return out


def _v1_to_v2(data: dict[str, Any]) -> dict[str, Any]:
    """v2 agrega Connection.database (opcional, no se inventa)."""
    return _restamp(data, 2)


def _v2_to_v3(data: dict[str, Any]) -> dict[str, Any]:
    """v3 agrega policies.toml; connections.toml solo cambia de versión."""
    return _restamp(data, 3)


def _v3_to_v4(data: dict[str, Any]) -> dict[str, Any]:
    """v4 agrega HistoryEntry y contratos de esquema; connections.toml solo cambia de versión."""
    return _restamp(data, 4)


def _v4_to_v5(data: dict[str, Any]) -> dict[str, Any]:
    """v5 agrega Engine.MONGODB; connections.toml solo cambia de versión."""
    return _restamp(data, 5)


def _v5_to_v6(data: dict[str, Any]) -> dict[str, Any]:
    """v6 agrega Connection.tls, auth_source y credenciales de proxy (todos opcionales)."""
    return _restamp(data, 6)


def _v6_to_v7(data: dict[str, Any]) -> dict[str, Any]:
    """v7 agrega StatementReport.warnings (runtime); connections.toml solo cambia de versión."""
    return _restamp(data, 7)


# Clave = versión de origen; la función devuelve el documento en origen + 1.
MIGRATIONS: dict[int, Migration] = {
    1: _v1_to_v2,
    2: _v2_to_v3,
    3: _v3_to_v4,
    4: _v4_to_v5,
    5: _v5_to_v6,
    6: _v6_to_v7,
}


def _check_entries(data: Mapping[str, Any], version: int) -> None:
    for key in ENTRY_KEYS:
        items = data.get(key)
        if not isinstance(items, list):
            continue
        for i, item in enumerate(items):
            if isinstance(item, dict) and "schema_version" in item:
                found = item["schema_version"]
                if type(found) is not int or found != version:
                    raise ConfigError(
                        "",
                        None,
                        f"{key}[{i}].schema_version",
                        f"la entrada declara versión {found!r}, el archivo es versión {version}",
                    )


def migrate(
    data: Mapping[str, Any],
    migrations: Mapping[int, Migration] | None = None,
    current: int = SCHEMA_VERSION,
) -> dict[str, Any]:
    steps = MIGRATIONS if migrations is None else migrations
    out = dict(data)
    version = out.get("schema_version", 1)
    if type(version) is not int:
        raise ConfigError("", None, "schema_version", "se esperaba un entero")
    if version > current:
        raise ConfigError(
            "",
            None,
            "schema_version",
            f"versión {version} más nueva que la soportada ({current}), actualiza tdb",
        )
    _check_entries(out, version)
    while version < current:
        step = steps.get(version)
        if step is None:
            raise ConfigError(
                "", None, "schema_version", f"sin migración desde la versión {version}"
            )
        out = dict(step(out))
        version += 1
        out["schema_version"] = version
    out["schema_version"] = current
    return out
