# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Lee dataSources.xml, dataSources.local.xml y sshConfigs.xml de DataGrip y arma conexiones tdb.
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tdb_contracts import Connection, ContractError, Environment

from tdb_importer.errors import DataGripFileError
from tdb_importer.jdbc import DEFAULT_PORTS, JdbcError, engine_for, parse_url
from tdb_importer.model import (
    ImportedItem,
    ImportReport,
    ImportResult,
    SkippedItem,
)
from tdb_importer.slug import slugify, unique_slug
from tdb_importer.xmlio import parse_xml, text_of

DATA_SOURCES = "dataSources.xml"
LOCAL_DEFAULT = "dataSources.local.xml"
ENV_COLORS = {"local": "green", "develop": "yellow", "production": "red"}
DEFAULT_ENV = "default"
DEFAULT_AUTH = "KEY_PAIR"
TUNNEL_AUTH = {"KEY_PAIR", "OPEN_SSH"}


@dataclass(frozen=True, slots=True)
class _SshConfig:
    host: str
    port: str
    user: str
    auth: str
    key_path: str


def _expand(path: str) -> str:
    return os.path.expanduser(path.replace("$USER_HOME$", str(Path.home())))


def find_ssh_configs() -> Path | None:
    found = sorted(
        Path.home().glob(".config/JetBrains/*/options/sshConfigs.xml"),
        key=lambda p: p.stat().st_mtime,
    )
    return found[-1] if found else None


def _load_ssh_configs(path: Path | None) -> dict[str, _SshConfig]:
    if path is None:
        return {}
    root = parse_xml(Path(path))
    out: dict[str, _SshConfig] = {}
    for el in root.iter("sshConfig"):
        cid = (el.get("id") or "").strip()
        if cid:
            out[cid] = _SshConfig(
                host=(el.get("host") or "").strip(),
                port=(el.get("port") or "").strip(),
                user=(el.get("username") or "").strip(),
                auth=(el.get("authType") or DEFAULT_AUTH).strip().upper(),
                key_path=(el.get("keyPath") or "").strip(),
            )
    return out


def _local_index(root: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    by_uuid: dict[str, Any] = {}
    by_name: dict[str, Any] = {}
    for el in root.iter("data-source"):
        if uuid := (el.get("uuid") or "").strip():
            by_uuid[uuid] = el
        if name := (el.get("name") or "").strip():
            by_name.setdefault(name, el)
    return by_uuid, by_name


def _tunnel(
    local: Any, ssh: dict[str, _SshConfig], name: str, warnings: list[str]
) -> dict[str, Any] | None:
    props = local.find("ssh-properties") if local is not None else None
    if props is None or text_of(props, "enabled").lower() != "true":
        return None
    cfg = ssh.get(text_of(props, "ssh-config-id"))
    if cfg is None:
        warnings.append(f"{name}: config SSH inexistente, importada sin túnel")
        return None
    if cfg.auth not in TUNNEL_AUTH:
        if cfg.auth == "PASSWORD":
            warnings.append(
                f"{name}: SSH con contraseña, importada sin túnel (la contraseña SSH no se importa)"
            )
            return None
        raise ValueError("tipo de autenticación SSH no soportado")
    spec: dict[str, Any] = {"host": cfg.host}
    if cfg.port:
        spec["port"] = int(cfg.port) if cfg.port.isdigit() else cfg.port
    if cfg.user:
        spec["user"] = cfg.user
    if cfg.auth == "KEY_PAIR" and cfg.key_path:
        spec["identity_file"] = _expand(cfg.key_path)
    return {"kind": "ssh", "ssh": spec}


def _convert(
    ds: Any,
    local: Any,
    ssh: dict[str, _SshConfig],
    used: set[str],
    warnings: list[str],
) -> tuple[Connection | None, str]:
    name = (ds.get("name") or "").strip()
    if not name:
        return None, "sin nombre"
    driver = text_of(ds, "driver-ref")
    if not driver:
        return None, "sin driver-ref"
    engine = engine_for(driver)
    if engine is None:
        return None, f"driver no soportado: {driver[:40]}"
    url = text_of(ds, "jdbc-url")
    if not url:
        return None, "sin jdbc-url"
    try:
        target = parse_url(url, engine)
    except JdbcError as exc:
        return None, str(exc)
    user = text_of(local, "user-name") if local is not None else ""
    if not user:
        return None, "usuario vacío"
    group = (ds.get("group") or "").strip()
    try:
        tunnel = _tunnel(local, ssh, name, warnings)
    except ValueError as exc:
        return None, str(exc)
    conn_id = unique_slug(slugify(name), used)
    data: dict[str, Any] = {
        "id": conn_id,
        "name": name,
        "folder": group,
        "engine": engine.value,
        "host": target.host,
        "port": target.port if target.port is not None else DEFAULT_PORTS[engine],
        "user": user,
        "environment": slugify(group, DEFAULT_ENV),
        "secret_ref": f"tdb/{conn_id}",
    }
    if target.database:
        data["database"] = target.database
    if tunnel:
        data["tunnel"] = tunnel
    try:
        return Connection.from_dict(data), ""
    except ContractError as exc:
        used.discard(conn_id)
        return None, f"no valida contra el contrato ({exc.path}: {exc.message})"


def _environments(connections: list[Connection]) -> tuple[Environment, ...]:
    seen: dict[str, Environment] = {}
    for c in connections:
        if c.environment not in seen:
            color = ENV_COLORS.get(c.environment, "cyan")
            seen[c.environment] = Environment(c.environment, color, c.environment)
    return tuple(seen.values())


def import_datagrip(
    idea_dir: Path,
    *,
    ssh_configs: Path | None = None,
    local_file: str = LOCAL_DEFAULT,
) -> ImportResult:
    if not local_file or local_file != Path(local_file).name or local_file in (".", ".."):
        raise DataGripFileError("--local-file debe ser un nombre de archivo sin ruta")
    idea = Path(idea_dir)
    warnings: list[str] = []
    ds_root = parse_xml(idea / DATA_SOURCES)
    local_path = idea / local_file
    if local_path.exists():
        by_uuid, by_name = _local_index(parse_xml(local_path))
    else:
        by_uuid, by_name = {}, {}
        warnings.append(f"{local_file} no existe: sin usuarios ni túneles")
    if ssh_configs is not None and not Path(ssh_configs).exists():
        raise DataGripFileError(f"{Path(ssh_configs).name}: no existe")
    ssh = _load_ssh_configs(ssh_configs if ssh_configs is not None else find_ssh_configs())

    used: set[str] = set()
    conns: list[Connection] = []
    items: list[ImportedItem] = []
    skipped: list[SkippedItem] = []
    remarks = 0
    for ds in ds_root.iter("data-source"):
        local = by_uuid.get((ds.get("uuid") or "").strip())
        if local is None:
            local = by_name.get((ds.get("name") or "").strip())
        conn, reason = _convert(ds, local, ssh, used, warnings)
        label = (ds.get("name") or "").strip() or "(sin nombre)"
        if conn is None:
            skipped.append(SkippedItem(label, reason))
            continue
        if text_of(ds, "remarks"):
            remarks += 1
        conns.append(conn)
        items.append(
            ImportedItem(
                conn.id,
                conn.name,
                conn.engine.value,
                conn.folder,
                conn.tunnel.kind.value != "none",
            )
        )
    report = ImportReport(tuple(items), tuple(skipped), tuple(warnings), remarks)
    return ImportResult(tuple(conns), _environments(conns), report)
