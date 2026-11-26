# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modelo puro del gestor de conexiones: formulario, validación con los contratos y referencias.
"""Sin Textual. El formulario de texto se convierte en el `dict` que valida `Connection.from_dict`;
el error del contrato se asigna al campo de la pantalla. Las contraseñas nunca entran aquí."""

from __future__ import annotations

import copy
import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field, replace
from typing import Any

from tdb_config import Config, clean_tls, policy_templates
from tdb_contracts import (
    Action,
    Connection,
    ContractError,
    Engine,
    Policy,
    SecretRef,
    TlsMode,
    TunnelKind,
)

ENGINES = tuple(e.value for e in Engine)
ENGINE_LABEL = {
    "mysql": "MySQL",
    "mariadb": "MariaDB",
    "postgresql": "PostgreSQL",
    "mongodb": "MongoDB",
}
DEFAULT_PORTS = {"mysql": 3306, "mariadb": 3306, "postgresql": 5432, "mongodb": 27017}
TUNNEL_KINDS = tuple(k.value for k in TunnelKind)
TUNNEL_LABEL = {"none": "Ninguno", "ssh": "SSH", "proxy": "Proxy SOCKS5"}
TLS_MODES = tuple(m.value for m in TlsMode)
DEFAULT_SSH_PORT = 22
DEFAULT_PROXY_PORT = 1080
MAX_REF_ID = 57
FORM_KEY = "_form"
MAX_ERRORS = 16

ACTION_LABEL = {
    Action.ALLOW: "permitir",
    Action.CONFIRM: "confirmar",
    Action.CONFIRM_TYPING_NAME: "teclear el nombre",
    Action.BLOCK: "bloquear",
}
_RANK = {Action.ALLOW: 0, Action.CONFIRM: 1, Action.CONFIRM_TYPING_NAME: 2, Action.BLOCK: 3}

_PATH_FIELD = {
    "id": "name",
    "name": "name",
    "folder": "folder",
    "engine": "engine",
    "host": "host",
    "port": "port",
    "user": "user",
    "database": "database",
    "environment": "environment",
    "auth_source": "auth_source",
    "tunnel.ssh.host": "ssh_host",
    "tunnel.ssh.port": "ssh_port",
    "tunnel.ssh.user": "ssh_user",
    "tunnel.ssh.jump": "ssh_jump",
    "tunnel.ssh.identity_file": "ssh_key",
    "tunnel.proxy.host": "proxy_host",
    "tunnel.proxy.port": "proxy_port",
    "tunnel.proxy.user": "proxy_user",
    "tunnel.proxy.secret_ref": "proxy_user",
    "tls.mode": "tls_mode",
    "tls.ca_file": "tls_ca",
    "tls.client_cert_file": "tls_cert",
    "tls.client_key_file": "tls_key",
}
# Valor válido que se pone en lugar del campo con error para seguir buscando otros errores.
_NEUTRAL: dict[str, Any] = {
    "name": "x",
    "host": "x",
    "user": "x",
    "port": 1,
    "environment": "x",
    "tunnel.ssh.host": "x",
    "tunnel.proxy.host": "x",
    "tunnel.proxy.port": 1,
    "tls.ca_file": "x",
    "tls.client_cert_file": "x",
    "tls.client_key_file": "x",
}
_FRIENDLY = {"no puede estar vacío": "obligatorio", "campo requerido": "obligatorio"}
_DIGITS = re.compile(r"^\d+$")
_REGEX_TAIL = re.compile(r"\s*\(\^.*\)$")

# Pestaña de cada campo (para saltar a la primera con error).
TAB_OF = {
    **dict.fromkeys(
        ("name", "folder", "engine", "host", "port", "user", "database", "environment"), "general"
    ),
    **dict.fromkeys(
        (
            "tunnel_kind",
            "ssh_host",
            "ssh_port",
            "ssh_user",
            "ssh_key",
            "ssh_jump",
            "proxy_host",
            "proxy_port",
            "proxy_user",
        ),
        "tunnel",
    ),
    **dict.fromkeys(("tls_mode", "tls_ca", "tls_cert", "tls_key", "auth_source"), "advanced"),
}


@dataclass
class ConnForm:
    """Texto de cada campo del formulario (sin contraseñas)."""

    name: str = ""
    folder: str = ""
    engine: str = "mysql"
    host: str = ""
    port: str = "3306"
    user: str = ""
    database: str = ""
    environment: str = ""
    tunnel_kind: str = "none"
    ssh_host: str = ""
    ssh_port: str = ""
    ssh_user: str = ""
    ssh_key: str = ""
    ssh_jump: str = ""
    proxy_host: str = ""
    proxy_port: str = ""
    proxy_user: str = ""
    tls_mode: str = "disabled"
    tls_ca: str = ""
    tls_cert: str = ""
    tls_key: str = ""
    auth_source: str = ""

    @classmethod
    def from_connection(cls, conn: Connection) -> ConnForm:
        ssh, proxy = conn.tunnel.ssh, conn.tunnel.proxy
        return cls(
            name=conn.name,
            folder=conn.folder,
            engine=conn.engine.value,
            host=conn.host,
            port=str(conn.port),
            user=conn.user,
            database=conn.database or "",
            environment=conn.environment,
            tunnel_kind=conn.tunnel.kind.value,
            ssh_host=ssh.host if ssh else "",
            ssh_port=str(ssh.port) if ssh else "",
            ssh_user=(ssh.user or "") if ssh else "",
            ssh_key=(ssh.identity_file or "") if ssh else "",
            ssh_jump=(ssh.jump or "") if ssh else "",
            proxy_host=proxy.host if proxy else "",
            proxy_port=str(proxy.port) if proxy else "",
            proxy_user=(proxy.user or "") if proxy else "",
            tls_mode=conn.tls.mode.value,
            tls_ca=conn.tls.ca_file or "",
            tls_cert=conn.tls.client_cert_file or "",
            tls_key=conn.tls.client_key_file or "",
            auth_source=conn.auth_source or "",
        )


@dataclass(frozen=True)
class Refs:
    """Referencias de llavero definitivas de la conexión (`None` = sin contraseña guardada)."""

    secret: str | None = None
    proxy: str | None = None


@dataclass(frozen=True)
class SaveRequest:
    """Lo que el formulario entrega al guardar. Las contraseñas no salen en `repr`."""

    connection: Connection
    original: Connection | None = None
    password: str | None = field(default=None, repr=False)
    proxy_password: str | None = field(default=None, repr=False)
    forget_secret: str | None = None
    forget_proxy: str | None = None

    @property
    def is_new(self) -> bool:
        return self.original is None


@dataclass(frozen=True)
class EnvRequest:
    """Ambiente a guardar: `template` reescribe la política `policy` (o la crea si no existe)."""

    name: str
    color: str
    policy: str
    template: str | None = None
    is_new: bool = False


def secret_ref_for(conn_id: str, taken: Collection[str] = ()) -> str:
    """`tdb/<id>` (o con sufijo si otra conexión ya usa esa referencia, p. ej. un proxy)."""
    ref, n = f"tdb/{conn_id[:64]}", 2
    while ref in taken:
        ref = f"tdb/{conn_id[:60]}-{n}"
        n += 1
    return ref


def proxy_ref_for(conn_id: str, taken: Collection[str] = ()) -> str:
    """`tdb/<id>-proxy` dentro del tope del contrato, distinta de las referencias en uso."""
    base = f"tdb/{conn_id[:MAX_REF_ID].rstrip('-_') or 'conexion'}-proxy"
    ref, n = base, 2
    while ref in taken:
        ref = f"{base}-{n}"
        n += 1
    return ref


def refs_in_use(config: Config, exclude_id: str | None = None) -> set[str]:
    """Referencias (contraseña y proxy) de todas las conexiones salvo `exclude_id`."""
    out: set[str] = set()
    for conn in config.connections:
        if conn.id == exclude_id:
            continue
        if conn.secret_ref is not None:
            out.add(conn.secret_ref.ref)
        proxy = conn.tunnel.proxy
        if proxy is not None and proxy.secret_ref is not None:
            out.add(proxy.secret_ref.ref)
    return out


def conn_refs(conn: Connection) -> Refs:
    proxy = conn.tunnel.proxy
    return Refs(
        conn.secret_ref.ref if conn.secret_ref else None,
        proxy.secret_ref.ref if proxy and proxy.secret_ref else None,
    )


def default_port(engine: str) -> int:
    return DEFAULT_PORTS.get(engine, 0)


def port_for_engine(old_engine: str, new_engine: str, port_text: str) -> str:
    """Propone el puerto del motor nuevo si el campo está vacío o conserva el del anterior."""
    text = port_text.strip()
    if not text or text == str(default_port(old_engine)):
        return str(default_port(new_engine))
    return port_text


def _opt(data: dict[str, Any], key: str, value: str) -> None:
    value = value.strip()
    if value:
        data[key] = value


def _port(text: str, label: str, errors: dict[str, str], key: str, *, required: bool) -> Any:
    text = text.strip()
    if not text:
        if required:
            errors[key] = "obligatorio"
            return 1
        return None
    if not _DIGITS.fullmatch(text):
        errors[key] = "se esperaba un entero"
        return 1
    return int(text)


def build_data(form: ConnForm, conn_id: str, refs: Refs) -> tuple[dict[str, Any], dict[str, str]]:
    """`dict` para `Connection.from_dict` y los errores de puerto (texto no numérico o vacío)."""
    errors: dict[str, str] = {}
    data: dict[str, Any] = {
        "id": conn_id,
        "name": form.name.strip(),
        "engine": form.engine,
        "host": form.host.strip(),
        "port": _port(form.port, "puerto", errors, "port", required=True),
        "user": form.user.strip(),
        "environment": form.environment.strip(),
    }
    _opt(data, "folder", form.folder)
    _opt(data, "database", form.database)
    if refs.secret is not None:
        data["secret_ref"] = refs.secret
    if form.tunnel_kind == "ssh":
        ssh: dict[str, Any] = {"host": form.ssh_host.strip()}
        port = _port(form.ssh_port, "puerto", errors, "ssh_port", required=False)
        if port is not None:
            ssh["port"] = port
        _opt(ssh, "user", form.ssh_user)
        _opt(ssh, "jump", form.ssh_jump)
        _opt(ssh, "identity_file", form.ssh_key)
        data["tunnel"] = {"kind": "ssh", "ssh": ssh}
    elif form.tunnel_kind == "proxy":
        proxy: dict[str, Any] = {
            "host": form.proxy_host.strip(),
            "port": _port(form.proxy_port, "puerto", errors, "proxy_port", required=True),
        }
        if form.proxy_user.strip() and refs.proxy is not None:
            proxy["user"] = form.proxy_user.strip()
            proxy["secret_ref"] = refs.proxy
        data["tunnel"] = {"kind": "proxy", "proxy": proxy}
    if form.tls_mode != TlsMode.DISABLED.value:
        tls: dict[str, Any] = {"mode": form.tls_mode}
        verifies = form.tls_mode in (TlsMode.VERIFY_CA.value, TlsMode.VERIFY_FULL.value)
        if verifies:
            tls["ca_file"] = form.tls_ca.strip()
        _opt(tls, "client_cert_file", form.tls_cert)
        _opt(tls, "client_key_file", form.tls_key)
        data["tls"] = tls
    if form.engine == Engine.MONGODB.value:
        _opt(data, "auth_source", form.auth_source)
    return data, errors


def _friendly(message: str) -> str:
    return _FRIENDLY.get(message) or _REGEX_TAIL.sub("", message)


def _neutralize(data: dict[str, Any], path: str) -> None:
    *parents, leaf = path.split(".")
    node: Any = data
    for part in parents:
        node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            return
    if not isinstance(node, dict):
        return
    if path in _NEUTRAL:
        node[leaf] = _NEUTRAL[path]
    else:
        node.pop(leaf, None)


def validate_data(data: dict[str, Any]) -> dict[str, str]:
    """Errores del contrato por campo (todos los que se puedan, uno por campo)."""
    errors: dict[str, str] = {}
    work = copy.deepcopy(data)
    for _ in range(MAX_ERRORS):
        try:
            Connection.from_dict(work)
        except ContractError as exc:
            key = _PATH_FIELD.get(exc.path)
            if key is None or key in errors:
                errors.setdefault(FORM_KEY, f"{exc.path}: {_friendly(exc.message)}")
                break
            errors[key] = _friendly(exc.message)
            _neutralize(work, exc.path)
        else:
            break
    return errors


def validate_form(
    form: ConnForm,
    conn_id: str,
    refs: Refs,
    environments: Iterable[str] = (),
) -> dict[str, str]:
    """Errores por campo (`{}` = válido). `environments` limita el ambiente a los existentes."""
    data, errors = build_data(form, conn_id, refs)
    errors = {**validate_data(data), **errors}
    if "environment" not in errors and form.environment.strip():
        names = set(environments)
        if names and form.environment.strip() not in names:
            errors["environment"] = "el ambiente no existe"
    return errors


def build_connection(form: ConnForm, conn_id: str, refs: Refs) -> Connection:
    """Conexión validada con el contrato; `ValueError` con el primer error si no lo es."""
    data, errors = build_data(form, conn_id, refs)
    if errors:
        raise ValueError(next(iter(errors.values())))
    try:
        conn = Connection.from_dict(data)
    except ContractError as exc:
        raise ValueError(f"{exc.path}: {_friendly(exc.message)}") from exc
    return clean_tls(conn)


REBUILD_FIELDS = ("engine", "host", "port", "user", "tunnel", "tls", "auth_source", "environment")


def needs_reconnect(old: Connection, new: Connection) -> bool:
    """Un cambio que una sesión abierta no ve (host, puerto, túnel, TLS, usuario, ambiente...)."""
    return any(getattr(old, f) != getattr(new, f) for f in REBUILD_FIELDS)


def rules_lines(policy: Policy | None) -> list[str]:
    """Reglas de la política en texto (una línea por regla)."""
    if policy is None:
        return ["política inexistente"]
    lines = [f"solo lectura: {'sí' if policy.read_only else 'no'}"]
    lines += [f"{risk.value}: {ACTION_LABEL[action]}" for risk, action in policy.rules]
    if not policy.rules and not policy.read_only:
        lines.append("sin reglas: todo se permite")
    return lines


def below_floor(policy: Policy | None) -> bool:
    """True si la política es más laxa que la plantilla `strict` (el piso seguro)."""
    if policy is None:
        return True
    if policy.read_only:
        return False
    floor = policy_templates()["strict"]
    return any(
        _RANK[policy.action_for(risk) or Action.ALLOW] < _RANK[action]
        for risk, action in floor.rules
    )


def default_environment(config: Config, policies: dict[str, Policy]) -> str:
    """Ambiente propuesto para una conexión nueva: el primero con política al menos estricta."""
    for env in config.environments:
        if not below_floor(policies.get(env.policy)):
            return env.name
    return config.environments[0].name if config.environments else ""


def folder_choices(config: Config) -> list[str]:
    """Carpetas existentes con todos sus prefijos, sin repetir y en orden alfabético."""
    seen: set[str] = set()
    for conn in config.connections:
        parts = [p for p in (s.strip() for s in conn.folder.split("/")) if p]
        for i in range(1, len(parts) + 1):
            seen.add("/".join(parts[:i]))
    return sorted(seen, key=lambda s: (s.casefold(), s))


def with_ref(conn: Connection, ref: str | None) -> Connection:
    return replace(conn, secret_ref=SecretRef(ref) if ref else None)


def summary_lines(conn: Connection, env_name: str = "", policy: Policy | None = None) -> list[str]:
    """Resumen legible de una conexión para el panel del gestor (sin secretos)."""
    tunnel = conn.tunnel
    if tunnel.ssh is not None:
        ssh = tunnel.ssh
        jump = f" vía {ssh.jump}" if ssh.jump else ""
        via = f"SSH {ssh.user + '@' if ssh.user else ''}{ssh.host}:{ssh.port}{jump}"
    elif tunnel.proxy is not None:
        px = tunnel.proxy
        auth = f" ({px.user})" if px.user else ""
        via = f"SOCKS5 {px.host}:{px.port}{auth}"
    else:
        via = "ninguno"
    tls = conn.tls.mode.value
    lines = [
        f"Nombre: {conn.name}",
        f"Id: {conn.id}",
        f"Carpeta: {conn.folder or '-'}",
        f"Motor: {ENGINE_LABEL.get(conn.engine.value, conn.engine.value)}",
        f"Servidor: {conn.host}:{conn.port}",
        f"Usuario: {conn.user}",
        f"Base: {conn.database or '-'}",
        f"Ambiente: {conn.environment}",
        f"Túnel: {via}",
        f"TLS: {tls}",
    ]
    if conn.auth_source:
        lines.append(f"authSource: {conn.auth_source}")
    saved = f"en el llavero ({conn.secret_ref.ref})" if conn.secret_ref else "se pide siempre"
    lines.append(f"Contraseña: {saved}")
    if policy is not None:
        lines.append(f"Política: {policy.name}")
        lines += [f"  {line}" for line in rules_lines(policy)]
    return lines


IMPORT_LIST_MAX = 15


def import_summary(
    result: Any, existing_ids: Collection[str] = (), blockers: Collection[str] = ()
) -> list[str]:
    """Resumen del ensayo de DataGrip: cuántas, grupos, túneles, omitidas y avisos."""
    from collections import Counter  # noqa: PLC0415

    report = result.report
    items = report.imported
    fresh = [i for i in items if i.id not in set(existing_ids)]
    lines = [f"Conexiones encontradas: {len(items)}"]
    if items:
        groups = Counter(i.group or "(sin grupo)" for i in items)
        lines.append("Grupos: " + ", ".join(f"{g} ({n})" for g, n in sorted(groups.items())))
        lines.append(f"Con túnel SSH: {sum(1 for i in items if i.has_tunnel)}")
        lines.append(
            f"Nuevas: {len(fresh)}; ya existen en tu configuración: {len(items) - len(fresh)}"
        )
    skipped = report.skipped
    lines.append(f"Omitidas: {len(skipped)}")
    lines.extend(f"  - {s.name}: {s.reason}" for s in skipped[:IMPORT_LIST_MAX])
    if len(skipped) > IMPORT_LIST_MAX:
        lines.append(f"  … y {len(skipped) - IMPORT_LIST_MAX} más")
    if report.warnings:
        lines.append("Avisos:")
        lines.extend(f"  - {w}" for w in report.warnings[:IMPORT_LIST_MAX])
    if blockers:
        lines.append(
            "No se puede aplicar: faltan estas políticas en policies.toml: "
            + ", ".join(sorted(blockers))
            + ". Créalas en «Ambientes…» y repite el ensayo."
        )
    lines.append(
        "Las contraseñas no se importan: se piden al conectar y se guardan con «Recordar»."
    )
    return lines
