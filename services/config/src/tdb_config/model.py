# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modelo Config, reglas cruzadas, operaciones puras sobre conexiones y árbol de carpetas.
from __future__ import annotations

from dataclasses import dataclass, replace

from tdb_contracts import Connection, Environment

from tdb_config.errors import ConfigError


@dataclass(frozen=True, slots=True)
class Config:
    environments: tuple[Environment, ...] = ()
    connections: tuple[Connection, ...] = ()


def validate(config: Config) -> None:
    """Reglas cruzadas: ambientes e ids únicos, ambiente de cada conexión existente."""
    names: set[str] = set()
    for i, env in enumerate(config.environments):
        if env.name in names:
            raise ConfigError(
                "", None, f"environments[{i}].name", f"ambiente duplicado: {env.name}"
            )
        names.add(env.name)
    ids: set[str] = set()
    for i, conn in enumerate(config.connections):
        if conn.id in ids:
            raise ConfigError("", None, f"connections[{i}].id", f"id duplicado: {conn.id}")
        ids.add(conn.id)
        if conn.environment not in names:
            raise ConfigError(
                "",
                None,
                f"connections[{i}].environment",
                f"ambiente inexistente: {conn.environment}",
            )


def add_connection(config: Config, connection: Connection) -> Config:
    new = replace(config, connections=(*config.connections, connection))
    validate(new)
    return new


def _index(config: Config, conn_id: str) -> int:
    for i, conn in enumerate(config.connections):
        if conn.id == conn_id:
            return i
    raise ConfigError("", None, "connections", f"conexión inexistente: {conn_id}")


def update_connection(config: Config, connection: Connection) -> Config:
    """Reemplaza la conexión con el mismo id, conservando su posición."""
    i = _index(config, connection.id)
    items = (*config.connections[:i], connection, *config.connections[i + 1 :])
    new = replace(config, connections=items)
    validate(new)
    return new


def remove_connection(config: Config, conn_id: str) -> Config:
    i = _index(config, conn_id)
    return replace(config, connections=(*config.connections[:i], *config.connections[i + 1 :]))


@dataclass(frozen=True, slots=True)
class FolderNode:
    name: str
    path: str
    folders: tuple[FolderNode, ...] = ()
    connections: tuple[Connection, ...] = ()


def folder_segments(folder: str) -> tuple[str, ...]:
    return tuple(s for s in (p.strip() for p in folder.split("/")) if s)


def _sort_key(text: str) -> tuple[str, str]:
    return (text.casefold(), text)


def folder_tree(connections: tuple[Connection, ...] | list[Connection]) -> FolderNode:
    """Árbol anidado: carpetas por nombre y conexiones por nombre/id, sin distinguir mayúsculas."""
    root: dict = {"folders": {}, "connections": []}
    for conn in connections:
        node = root
        for seg in folder_segments(conn.folder):
            node = node["folders"].setdefault(seg, {"folders": {}, "connections": []})
        node["connections"].append(conn)

    def build(name: str, path: str, node: dict) -> FolderNode:
        subs = tuple(
            build(n, f"{path}/{n}" if path else n, node["folders"][n])
            for n in sorted(node["folders"], key=_sort_key)
        )
        conns = tuple(sorted(node["connections"], key=lambda c: (*_sort_key(c.name), c.id)))
        return FolderNode(name, path, subs, conns)

    return build("", "", root)
