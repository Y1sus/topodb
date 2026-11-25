# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Contrato Connection: conexión a una BD con su túnel y referencia al secreto.
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from tdb_contracts._validate import (
    SLUG_RE,
    check_keys,
    expect_mapping,
    get_enum,
    get_host,
    get_int,
    get_str,
    join,
    normalize_host,
)
from tdb_contracts.errors import ContractError
from tdb_contracts.version import SCHEMA_VERSION

SECRET_REF_RE = re.compile(r"^tdb/[a-z0-9][a-z0-9_-]{0,63}$")
SSH_USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
SSH_KEY_RE = re.compile(r"^[^-\s][^\s]*$")
PROXY_USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.@+-]{0,254}$")
AUTH_SOURCE_RE = re.compile(r"^(\$external|[A-Za-z0-9_][A-Za-z0-9_.-]{0,63})$")
PATH_RE = re.compile(r"^[^-\x00-\x1f\x7f][^\x00-\x1f\x7f]*$")
MAX_PATH_LEN = 4096


@dataclass(frozen=True, slots=True)
class JumpHop:
    """Un salto de `jump`: `[usuario@]host[:puerto]`, IPv6 literal entre corchetes."""

    host: str
    port: int = 22
    user: str | None = None


def parse_jump(spec: str) -> tuple[JumpHop, ...]:
    """Saltos de una lista separada por comas; ValueError si alguno es inválido."""
    hops: list[JumpHop] = []
    for raw in spec.split(","):
        user, at_sign, rest = raw.rpartition("@")
        if (at_sign and not SSH_USER_RE.fullmatch(user)) or not rest:
            raise ValueError(f"salto inválido: {raw!r}")
        if rest.startswith("["):
            host_part, close, tail = rest[1:].partition("]")
            if not close or ":" not in host_part or (tail and not tail.startswith(":")):
                raise ValueError(f"salto inválido: {raw!r}")
            port_text = tail[1:] if tail else ""
            if tail and not port_text:
                raise ValueError(f"salto inválido: {raw!r}")
            host = normalize_host(host_part)
        else:
            host_part, colon, port_text = rest.partition(":")
            if colon and not port_text:
                raise ValueError(f"salto inválido: {raw!r}")
            host = None if ":" in host_part else normalize_host(host_part)
        if host is None or (port_text and not (port_text.isascii() and port_text.isdigit())):
            raise ValueError(f"salto inválido: {raw!r}")
        port = int(port_text) if port_text else 22
        if not 1 <= port <= 65535:
            raise ValueError(f"puerto de salto fuera de rango: {raw!r}")
        hops.append(JumpHop(host=host, port=port, user=user if at_sign else None))
    return tuple(hops)


class Engine(StrEnum):
    MYSQL = "mysql"
    MARIADB = "mariadb"
    POSTGRESQL = "postgresql"
    MONGODB = "mongodb"


class TlsMode(StrEnum):
    DISABLED = "disabled"
    REQUIRED = "required"
    VERIFY_CA = "verify_ca"
    VERIFY_FULL = "verify_full"


class TunnelKind(StrEnum):
    NONE = "none"
    SSH = "ssh"
    PROXY = "proxy"


@dataclass(frozen=True, slots=True)
class SecretRef:
    ref: str

    @classmethod
    def parse(cls, value: Any, path: str) -> SecretRef:
        if not isinstance(value, str) or not SECRET_REF_RE.fullmatch(value):
            raise ContractError(path, f"referencia inválida, formato {SECRET_REF_RE.pattern}")
        return cls(value)


def _get_path(d: Any, key: str, path: str) -> str | None:
    """Ruta de archivo (nunca su contenido): acotada, sin controles ni `-` inicial."""
    value = get_str(d, key, path, default=None)
    if value is not None and (len(value) > MAX_PATH_LEN or not PATH_RE.fullmatch(value)):
        raise ContractError(
            join(path, key),
            f"ruta inválida (hasta {MAX_PATH_LEN} caracteres, sin controles ni '-' inicial)",
        )
    return value


@dataclass(frozen=True, slots=True)
class Tls:
    """TLS del motor: modo y rutas de certificados. Nunca contenido de claves ni contraseñas."""

    mode: TlsMode = TlsMode.DISABLED
    ca_file: str | None = None
    client_cert_file: str | None = None
    client_key_file: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Tls:
        d = expect_mapping(data, path)
        check_keys(d, path, ["mode"], ["ca_file", "client_cert_file", "client_key_file"])
        mode = get_enum(d, "mode", path, TlsMode)
        files = {
            k: _get_path(d, k, path) for k in ("ca_file", "client_cert_file", "client_key_file")
        }
        verifies = mode in (TlsMode.VERIFY_CA, TlsMode.VERIFY_FULL)
        if mode is TlsMode.DISABLED:
            for key, value in files.items():
                if value is not None:
                    raise ContractError(join(path, key), "no permitido con mode=disabled")
        if verifies and files["ca_file"] is None:
            raise ContractError(join(path, "ca_file"), f"requerido con mode={mode.value}")
        if not verifies and files["ca_file"] is not None:
            raise ContractError(join(path, "ca_file"), "solo con mode=verify_ca o verify_full")
        if (files["client_cert_file"] is None) != (files["client_key_file"] is None):
            missing = "client_key_file" if files["client_key_file"] is None else "client_cert_file"
            raise ContractError(join(path, missing), "cert y key del cliente van juntos")
        return cls(mode=mode, **files)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"mode": self.mode.value}
        for key in ("ca_file", "client_cert_file", "client_key_file"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out


@dataclass(frozen=True, slots=True)
class SshTunnel:
    host: str
    port: int = 22
    user: str | None = None
    jump: str | None = None
    identity_file: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> SshTunnel:
        d = expect_mapping(data, path)
        check_keys(d, path, ["host"], ["port", "user", "jump", "identity_file"])
        return cls(
            host=get_host(d, "host", path),
            port=get_int(d, "port", path, 1, 65535, default=22),
            user=get_str(d, "user", path, pattern=SSH_USER_RE, default=None),
            jump=cls._jump(d, path),
            identity_file=get_str(d, "identity_file", path, pattern=SSH_KEY_RE, default=None),
        )

    @staticmethod
    def _jump(d: Any, path: str) -> str | None:
        value = get_str(d, "jump", path, default=None)
        if value is not None:
            try:
                parse_jump(value)
            except ValueError:
                raise ContractError(
                    join(path, "jump"),
                    "formato inválido ([usuario@]host[:puerto], IPv6 entre corchetes)",
                ) from None
        return value

    @property
    def jump_hops(self) -> tuple[JumpHop, ...]:
        return parse_jump(self.jump) if self.jump else ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"host": self.host, "port": self.port}
        for key in ("user", "jump", "identity_file"):
            if getattr(self, key) is not None:
                out[key] = getattr(self, key)
        return out


@dataclass(frozen=True, slots=True)
class ProxySpec:
    """Proxy SOCKS5; `user` y `secret_ref` (contraseña en el llavero) van juntos o ninguno."""

    host: str
    port: int
    user: str | None = None
    secret_ref: SecretRef | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> ProxySpec:
        d = expect_mapping(data, path)
        check_keys(d, path, ["host", "port"], ["user", "secret_ref"])
        user = get_str(d, "user", path, pattern=PROXY_USER_RE, default=None)
        secret_ref = (
            SecretRef.parse(d["secret_ref"], join(path, "secret_ref"))
            if "secret_ref" in d
            else None
        )
        if user is not None and secret_ref is None:
            raise ContractError(join(path, "secret_ref"), "requerido con user")
        if user is None and secret_ref is not None:
            raise ContractError(join(path, "user"), "requerido con secret_ref")
        return cls(
            host=get_host(d, "host", path),
            port=get_int(d, "port", path, 1, 65535),
            user=user,
            secret_ref=secret_ref,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"host": self.host, "port": self.port}
        if self.user is not None:
            out["user"] = self.user
        if self.secret_ref is not None:
            out["secret_ref"] = self.secret_ref.ref
        return out


@dataclass(frozen=True, slots=True)
class Tunnel:
    kind: TunnelKind = TunnelKind.NONE
    ssh: SshTunnel | None = None
    proxy: ProxySpec | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Tunnel:
        d = expect_mapping(data, path)
        check_keys(d, path, ["kind"], ["ssh", "proxy"])
        kind = get_enum(d, "kind", path, TunnelKind)
        wanted = {TunnelKind.SSH: "ssh", TunnelKind.PROXY: "proxy"}.get(kind)
        for block in ("ssh", "proxy"):
            if block == wanted and block not in d:
                raise ContractError(join(path, block), f"requerido con kind={kind.value}")
            if block != wanted and block in d:
                raise ContractError(join(path, block), f"no permitido con kind={kind.value}")
        return cls(
            kind=kind,
            ssh=SshTunnel.from_dict(d["ssh"], join(path, "ssh")) if "ssh" in d else None,
            proxy=ProxySpec.from_dict(d["proxy"], join(path, "proxy")) if "proxy" in d else None,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"kind": self.kind.value}
        if self.ssh is not None:
            out["ssh"] = self.ssh.to_dict()
        if self.proxy is not None:
            out["proxy"] = self.proxy.to_dict()
        return out


@dataclass(frozen=True, slots=True)
class Connection:
    id: str
    name: str
    engine: Engine
    host: str
    port: int
    user: str
    environment: str
    database: str | None = None
    folder: str = ""
    secret_ref: SecretRef | None = None
    tunnel: Tunnel = Tunnel()
    tls: Tls = Tls()
    auth_source: str | None = None

    @classmethod
    def from_dict(cls, data: Any, path: str = "") -> Connection:
        d = expect_mapping(data, path)
        check_keys(
            d,
            path,
            ["id", "name", "engine", "host", "port", "user", "environment"],
            ["database", "folder", "secret_ref", "tunnel", "tls", "auth_source"],
            versioned=True,
        )
        conn = cls(
            id=get_str(d, "id", path, pattern=SLUG_RE),
            name=get_str(d, "name", path),
            engine=get_enum(d, "engine", path, Engine),
            host=get_host(d, "host", path),
            port=get_int(d, "port", path, 1, 65535),
            user=get_str(d, "user", path),
            environment=get_str(d, "environment", path, pattern=SLUG_RE),
            database=get_str(d, "database", path, default=None),
            folder=get_str(d, "folder", path, allow_empty=True, default=""),
            secret_ref=(
                SecretRef.parse(d["secret_ref"], join(path, "secret_ref"))
                if "secret_ref" in d
                else None
            ),
            tunnel=(
                Tunnel.from_dict(d["tunnel"], join(path, "tunnel")) if "tunnel" in d else Tunnel()
            ),
            tls=Tls.from_dict(d["tls"], join(path, "tls")) if "tls" in d else Tls(),
            auth_source=get_str(d, "auth_source", path, pattern=AUTH_SOURCE_RE, default=None),
        )
        if conn.auth_source is not None and conn.engine is not Engine.MONGODB:
            raise ContractError(
                join(path, "auth_source"),
                f"solo válido con engine=mongodb, no con {conn.engine.value}",
            )
        return conn

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "name": self.name,
            "folder": self.folder,
            "engine": self.engine.value,
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "environment": self.environment,
            "tunnel": self.tunnel.to_dict(),
        }
        if self.database is not None:
            out["database"] = self.database
        if self.secret_ref is not None:
            out["secret_ref"] = self.secret_ref.ref
        if self.tls != Tls():
            out["tls"] = self.tls.to_dict()
        if self.auth_source is not None:
            out["auth_source"] = self.auth_source
        return out


def connections_from_list(data: Any, path: str = "connections") -> tuple[Connection, ...]:
    if not isinstance(data, (list, tuple)):
        raise ContractError(path, "se esperaba una lista")
    return tuple(Connection.from_dict(item, f"{path}[{i}]") for i, item in enumerate(data))
