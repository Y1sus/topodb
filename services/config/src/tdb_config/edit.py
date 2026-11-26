# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Helpers puros de edición del gestor de conexiones: ids, carpetas, ambientes, TLS y plantillas.
from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import replace

from tdb_contracts import (
    Action,
    Connection,
    ContractError,
    Environment,
    Policy,
    Risk,
    Tls,
    TlsMode,
)

from tdb_config.errors import ConfigError
from tdb_config.model import Config, folder_segments, validate

MAX_ID = 64
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DEFAULT_ID = "conexion"


def slugify_id(name: str, existing_ids: Collection[str] = ()) -> str:
    """Id válido (`SLUG_RE`) derivado del nombre y distinto de `existing_ids` (sufijo -2, -3...)."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:MAX_ID].strip("-")
    base = base or DEFAULT_ID
    taken = set(existing_ids)
    if base not in taken:
        return base
    n = 2
    while True:
        suffix = f"-{n}"
        candidate = base[: MAX_ID - len(suffix)].rstrip("-") + suffix
        if candidate not in taken:
            return candidate
        n += 1


def _index(config: Config, conn_id: str) -> int:
    for i, conn in enumerate(config.connections):
        if conn.id == conn_id:
            return i
    raise ConfigError("", None, "connections", f"conexión inexistente: {conn_id}")


def duplicate_connection(config: Config, conn_id: str, new_name: str) -> Config:
    """Copia la conexión (justo después de la original) con id nuevo y sin `secret_ref` propio."""
    i = _index(config, conn_id)
    new_id = slugify_id(new_name, {c.id for c in config.connections})
    copy = replace(config.connections[i], id=new_id, name=new_name, secret_ref=None)
    items = (*config.connections[: i + 1], copy, *config.connections[i + 1 :])
    new = replace(config, connections=items)
    validate(new)
    return new


def _folder(folder: str) -> str:
    return "/".join(folder_segments(folder))


def move_connection(config: Config, conn_id: str, folder: str) -> Config:
    i = _index(config, conn_id)
    moved = replace(config.connections[i], folder=_folder(folder))
    return replace(
        config, connections=(*config.connections[:i], moved, *config.connections[i + 1 :])
    )


def rename_folder(config: Config, old: str, new: str) -> Config:
    """Renombra la carpeta `old` y sus subcarpetas; ConfigError si ninguna conexión la usa."""
    old_seg, new_seg = folder_segments(old), folder_segments(new)
    if not old_seg:
        raise ConfigError("", None, "folder", "carpeta de origen vacía")
    out: list[Connection] = []
    hits = 0
    for conn in config.connections:
        seg = folder_segments(conn.folder)
        if seg[: len(old_seg)] == old_seg:
            hits += 1
            conn = replace(conn, folder="/".join((*new_seg, *seg[len(old_seg) :])))
        out.append(conn)
    if not hits:
        raise ConfigError("", None, "folder", f"carpeta inexistente: {old}")
    return replace(config, connections=tuple(out))


def _check_environment(env: Environment) -> None:
    try:
        Environment.from_dict(env.to_dict())
    except ContractError as exc:
        raise ConfigError("", None, f"environment.{exc.path}".rstrip("."), exc.message) from None


def add_environment(config: Config, env: Environment) -> Config:
    _check_environment(env)
    new = replace(config, environments=(*config.environments, env))
    validate(new)
    return new


def _env_index(config: Config, name: str) -> int:
    for i, env in enumerate(config.environments):
        if env.name == name:
            return i
    raise ConfigError("", None, "environments", f"ambiente inexistente: {name}")


def update_environment(config: Config, env: Environment) -> Config:
    """Reemplaza el ambiente con el mismo nombre (color o política), conservando su posición."""
    _check_environment(env)
    i = _env_index(config, env.name)
    items = (*config.environments[:i], env, *config.environments[i + 1 :])
    return replace(config, environments=items)


def remove_environment(config: Config, name: str) -> Config:
    i = _env_index(config, name)
    users = [c.id for c in config.connections if c.environment == name]
    if users:
        raise ConfigError(
            "",
            None,
            f"environments[{i}]",
            f"el ambiente {name} tiene {len(users)} conexión(es): {', '.join(users[:3])}",
        )
    return replace(config, environments=(*config.environments[:i], *config.environments[i + 1 :]))


def clean_tls(connection: Connection) -> Connection:
    """Con `tls.mode == disabled` deja sin rutas (el contrato las rechaza); otro modo no cambia."""
    if connection.tls.mode is TlsMode.DISABLED and connection.tls != Tls():
        return replace(connection, tls=Tls())
    return connection


_TEMPLATES: dict[str, Policy] = {
    "open": Policy(name="open"),
    "strict": Policy(
        name="strict",
        rules=(
            (Risk.DELETE_WITHOUT_WHERE, Action.BLOCK),
            (Risk.UPDATE_WITHOUT_WHERE, Action.BLOCK),
            (Risk.DROP, Action.BLOCK),
            (Risk.TRUNCATE, Action.BLOCK),
            (Risk.DDL, Action.CONFIRM_TYPING_NAME),
            (Risk.WRITE, Action.CONFIRM),
        ),
    ),
    "read_only": Policy(
        name="read_only",
        read_only=True,
        rules=(
            (Risk.DELETE_WITHOUT_WHERE, Action.BLOCK),
            (Risk.UPDATE_WITHOUT_WHERE, Action.BLOCK),
            (Risk.DROP, Action.BLOCK),
            (Risk.TRUNCATE, Action.BLOCK),
            (Risk.DDL, Action.BLOCK),
            (Risk.WRITE, Action.BLOCK),
        ),
    ),
}


def policy_templates() -> dict[str, Policy]:
    return dict(_TEMPLATES)


def apply_policy_template(
    policies: dict[str, Policy], name: str, template: str | Policy
) -> dict[str, Policy]:
    """Política `name` con las reglas de la plantilla (`open`, `strict`, `read_only`), sin mutar."""
    if isinstance(template, str):
        if template not in _TEMPLATES:
            raise ConfigError("", None, "template", f"plantilla desconocida: {template}")
        template = _TEMPLATES[template]
    if not SLUG_RE.fullmatch(name):
        raise ConfigError("", None, f"policies.{name}", "nombre de política inválido")
    return {**policies, name: replace(template, name=name)}
