# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Carga, validación y guardado atómico de policies.toml y sus referencias desde connections.toml.
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import tomli_w
from tdb_contracts import SCHEMA_VERSION, ContractError, Policy, Risk

from tdb_config.errors import ConfigError
from tdb_config.io import check_expected, load, parse_toml, read_text, write_atomic
from tdb_config.locate import locate, locate_key
from tdb_config.lock import config_lock, ensure_dir
from tdb_config.migrate import migrate
from tdb_config.model import Config
from tdb_config.paths import CONNECTIONS_FILE, POLICIES_FILE, policies_path

TOP_KEYS = frozenset({"schema_version", "policies"})
# policies.toml nació en v3: versión ausente = vigente; 3..vigente se aceptan sin cambios.
POLICIES_BIRTH_VERSION = 3
POLICY_MIGRATIONS: dict[int, Any] = {v: dict for v in range(POLICIES_BIRTH_VERSION, SCHEMA_VERSION)}


def _fail(text: str, file: str, parts: tuple[str, ...], message: str) -> ConfigError:
    return ConfigError(file, locate_key(text, parts), ".".join(parts), message)


def _policy(text: str, file: str, name: str, table: Any) -> Policy:
    parts = ("policies", name)
    if not isinstance(table, dict):
        raise _fail(text, file, parts, "se esperaba una tabla de política")
    for reserved in ("name", "schema_version"):
        if reserved in table:
            msg = (
                "el nombre sale de la clave de la tabla"
                if reserved == "name"
                else "la versión va solo en el encabezado del archivo"
            )
            raise _fail(text, file, (*parts, reserved), msg)
    try:
        return Policy.from_dict({"name": name, **table})
    except ContractError as exc:
        where = parts if exc.path in ("", "name") else (*parts, exc.path)
        raise _fail(text, file, where, exc.message) from None


def loads_policies(text: str, file: str = POLICIES_FILE) -> dict[str, Policy]:
    data = parse_toml(text, file)
    try:
        data = migrate(
            {**data, "schema_version": data.get("schema_version", SCHEMA_VERSION)},
            POLICY_MIGRATIONS,
        )
    except ConfigError as err:
        raise err.located(file, locate(text, err.path) if err.path else None) from None
    for key in data:
        if key not in TOP_KEYS:
            raise _fail(text, file, (str(key),), "campo desconocido")
    tables = data.get("policies", {})
    if not isinstance(tables, dict):
        raise _fail(text, file, ("policies",), "se esperaba una tabla de políticas")
    return {name: _policy(text, file, name, table) for name, table in tables.items()}


def load_policies(path: Path | str) -> dict[str, Policy]:
    path = Path(path)
    text = read_text(path)
    return {} if text is None else loads_policies(text, path.name)


def to_policies_data(policies: dict[str, Policy]) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    for key, policy in policies.items():
        parts = f"policies.{key}"
        if key != policy.name:
            raise ConfigError("", None, parts, f"la clave no coincide con el nombre: {policy.name}")
        risks = [r for r, _ in policy.rules]
        if len(set(risks)) != len(risks):
            raise ConfigError("", None, parts, "regla duplicada")
        try:
            Policy.from_dict(policy.to_dict())
        except ContractError as exc:
            raise ConfigError("", None, f"{parts}.{exc.path}".rstrip("."), exc.message) from None
        table: dict[str, Any] = {"read_only": policy.read_only}
        for risk in Risk:
            if (action := policy.action_for(risk)) is not None:
                table[risk.value] = action.value
        tables[key] = table
    return (
        {"schema_version": SCHEMA_VERSION, "policies": tables}
        if tables
        else {"schema_version": SCHEMA_VERSION}
    )


def dumps_policies(policies: dict[str, Policy]) -> str:
    return tomli_w.dumps(to_policies_data(policies))


def save_policies(path: Path | str, policies: dict[str, Policy], *, backup: bool = False) -> None:
    write_atomic(Path(path), dumps_policies(policies), backup=backup)


def check_references(config: Config, policies: dict[str, Policy]) -> None:
    for i, env in enumerate(config.environments):
        if env.policy not in policies:
            raise ConfigError(
                "", None, f"environments[{i}].policy", f"política inexistente: {env.policy}"
            )


def load_dir(directory: Path | str) -> tuple[Config, dict[str, Policy]]:
    """Carga connections.toml y policies.toml del directorio y verifica las referencias."""
    directory = Path(directory)
    config = load(directory / CONNECTIONS_FILE)
    policies = load_policies(policies_path(directory))
    try:
        check_references(config, policies)
    except ConfigError as err:
        text = read_text(directory / CONNECTIONS_FILE) or ""
        raise err.located(CONNECTIONS_FILE, locate(text, err.path)) from None
    return config, policies


def update_policies(
    path: Path | str,
    change: Callable[[dict[str, Policy]], dict[str, Policy]],
    *,
    backup: bool = False,
    expected: str | None = None,
) -> dict[str, Policy]:
    """Leer-modificar-escribir de policies.toml bajo lock (`expected` como en `update`)."""
    path = Path(path)
    ensure_dir(path.parent)
    with config_lock(path.parent):
        check_expected(path, expected)
        policies = change(load_policies(path))
        save_policies(path, policies, backup=backup)
    return policies
