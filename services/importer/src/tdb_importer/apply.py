# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Escribe el resultado de la importación en connections.toml y policies.toml sin pisar nada.
from __future__ import annotations

import os
from pathlib import Path

from tdb_config import (
    CONNECTIONS_FILE,
    POLICIES_FILE,
    Config,
    check_references,
    config_lock,
    load,
    load_dir,
    load_policies,
    save,
    save_policies,
    validate,
)
from tdb_contracts import Policy

from tdb_importer.errors import ImportError
from tdb_importer.model import ApplyReport, ImportResult

LOCAL_RULES = {"delete_without_where": "confirm"}
DEVELOP_RULES = {
    "delete_without_where": "confirm",
    "update_without_where": "confirm",
    "drop": "confirm",
}
STRICT_RULES = {
    "delete_without_where": "block",
    "update_without_where": "block",
    "drop": "block",
    "truncate": "block",
    "ddl": "confirm_typing_name",
    "select_without_where_or_limit": "confirm",
    "write": "confirm",
    "unclassified": "block",
}
POLICY_RULES = {"local": LOCAL_RULES, "develop": DEVELOP_RULES, "production": STRICT_RULES}


def default_policy(name: str) -> Policy:
    """Política por ambiente; los grupos desconocidos reciben la estricta (falla cerrado)."""
    return Policy.from_dict({"name": name, **POLICY_RULES.get(name, STRICT_RULES)})


def _backup(path: Path) -> str:
    dest = path.with_name(path.name + ".bak")
    n = 1
    while dest.exists():
        n += 1
        dest = path.with_name(f"{path.name}.bak.{n}")
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(path.read_bytes())
        fh.flush()
        os.fsync(fh.fileno())
    return dest.name


def _merge(
    existing: Config, result: ImportResult
) -> tuple[Config, list[str], list[str], list[str]]:
    ids = {c.id for c in existing.connections}
    names = {e.name for e in existing.environments}
    added = [c for c in result.connections if c.id not in ids]
    dups = [c.id for c in result.connections if c.id in ids]
    envs = [e for e in result.environments if e.name not in names]
    needed = {c.environment for c in added}
    envs = [e for e in envs if e.name in needed]
    merged = Config(
        (*existing.environments, *envs),
        (*existing.connections, *added),
    )
    return merged, [c.id for c in added], dups, [e.name for e in envs]


def _apply_import(
    result: ImportResult,
    config_dir: Path,
    *,
    merge: bool = False,
    write_policies: bool = True,
) -> ApplyReport:
    directory = Path(config_dir)
    conn_path = directory / CONNECTIONS_FILE
    pol_path = directory / POLICIES_FILE
    exists = conn_path.exists()
    if exists and not merge:
        raise ImportError(f"{CONNECTIONS_FILE} ya existe: usa merge para agregar sin sobrescribir")

    base = Config(result.environments, result.connections)
    if exists:
        config, added, dups, envs_added = _merge(load(conn_path), result)
    else:
        config = base
        added = [c.id for c in result.connections]
        dups = []
        envs_added = [e.name for e in result.environments]
    validate(config)

    policies = load_policies(pol_path) if pol_path.exists() else {}
    new_policies = dict(policies)
    if write_policies and not pol_path.exists():
        for env in config.environments:
            new_policies[env.policy] = default_policy(env.policy)
    if new_policies:
        check_references(config, new_policies)

    changed = bool(added or envs_added) or not exists
    written: list[str] = []
    backups: list[str] = []
    if changed:
        if exists:
            backups.append(_backup(conn_path))
        if pol_path.exists():
            backups.append(_backup(pol_path))
        save(conn_path, config)
        written.append(CONNECTIONS_FILE)
        if new_policies != policies:
            save_policies(pol_path, new_policies)
            written.append(POLICIES_FILE)

    if pol_path.exists():
        loaded, _ = load_dir(directory)
    else:
        loaded = load(conn_path)
    if loaded != config:
        raise ImportError("la verificación posterior no coincide con lo escrito")
    notes = ()
    if not pol_path.exists() and config.environments:
        notes = (
            "no existe policies.toml: los ambientes apuntan a políticas inexistentes "
            "y tdb no abrirá este directorio hasta crearlo",
        )
    return ApplyReport(
        tuple(written), tuple(backups), tuple(added), tuple(dups), tuple(envs_added), notes
    )


def apply_import(
    result: ImportResult,
    config_dir: Path,
    *,
    merge: bool = False,
    write_policies: bool = True,
) -> ApplyReport:
    """Lee, respalda y escribe bajo un solo bloqueo: otra instancia no puede intercalarse."""
    with config_lock(Path(config_dir)):
        return _apply_import(result, config_dir, merge=merge, write_policies=write_policies)
