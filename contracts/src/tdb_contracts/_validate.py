# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Helpers de validación compartidos por los contratos. Fallan cerrado.
from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable, Mapping
from enum import Enum
from typing import Any

from tdb_contracts.errors import ContractError
from tdb_contracts.version import SCHEMA_VERSION

FORBIDDEN_KEYS = frozenset({"password", "passwd", "pwd", "passphrase"})
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
HOST_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")

_MISSING: Any = object()


def join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def at(path: str, index: int) -> str:
    return f"{path}[{index}]"


def expect_mapping(data: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise ContractError(path, "se esperaba una tabla")
    return data


def check_keys(
    data: Mapping[str, Any],
    path: str,
    required: Iterable[str],
    optional: Iterable[str] = (),
    *,
    versioned: bool = False,
) -> None:
    for key in data:
        if not isinstance(key, str):
            raise ContractError(path, "las claves deben ser texto")
        if key.lower() in FORBIDDEN_KEYS:
            raise ContractError(join(path, key), "las contraseñas no se guardan, usa secret_ref")
    allowed = set(required) | set(optional) | ({"schema_version"} if versioned else set())
    for key in data:
        if key not in allowed:
            raise ContractError(join(path, key), "campo desconocido")
    for key in required:
        if key not in data:
            raise ContractError(join(path, key), "campo requerido")
    if versioned:
        version = data.get("schema_version", SCHEMA_VERSION)
        if type(version) is not int or version != SCHEMA_VERSION:
            raise ContractError(
                join(path, "schema_version"), f"versión no soportada, se esperaba {SCHEMA_VERSION}"
            )


def get_str(
    data: Mapping[str, Any],
    key: str,
    path: str,
    *,
    pattern: re.Pattern[str] | None = None,
    allow_empty: bool = False,
    multiline: bool = False,
    default: Any = _MISSING,
) -> Any:
    if key not in data and default is not _MISSING:
        return default
    value = data[key]
    where = join(path, key)
    if not isinstance(value, str):
        raise ContractError(where, "se esperaba texto")
    if not value and not allow_empty:
        raise ContractError(where, "no puede estar vacío")
    if "\x00" in value or (not multiline and ("\n" in value or "\r" in value)):
        raise ContractError(where, "caracteres de control no permitidos")
    if pattern is not None and not pattern.fullmatch(value):
        raise ContractError(where, f"formato inválido ({pattern.pattern})")
    return value


def normalize_host(value: str) -> str | None:
    """Host sin corchetes si es nombre, IPv4 o IPv6 literal bien formado; None si no."""
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
        if ":" not in value:
            return None
    if ":" not in value:
        return value if HOST_RE.fullmatch(value) else None
    if "%" in value or not value.isascii():
        return None
    try:
        ipaddress.IPv6Address(value)
    except ValueError:
        return None
    return value


def get_host(data: Mapping[str, Any], key: str, path: str) -> str:
    """Texto de host validado (nombre, IPv4 o IPv6 sin zona) y guardado sin corchetes."""
    value = get_str(data, key, path)
    host = normalize_host(value)
    if host is None:
        raise ContractError(join(path, key), f"formato inválido ({HOST_RE.pattern} o IPv6 literal)")
    return host


def get_int(
    data: Mapping[str, Any],
    key: str,
    path: str,
    lo: int,
    hi: int,
    *,
    default: Any = _MISSING,
) -> Any:
    if key not in data and default is not _MISSING:
        return default
    value = data[key]
    where = join(path, key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(where, "se esperaba un entero")
    if not lo <= value <= hi:
        raise ContractError(where, f"fuera de rango ({lo}..{hi})")
    return value


def get_bool(data: Mapping[str, Any], key: str, path: str, *, default: Any = _MISSING) -> Any:
    if key not in data and default is not _MISSING:
        return default
    value = data[key]
    if not isinstance(value, bool):
        raise ContractError(join(path, key), "se esperaba verdadero o falso")
    return value


def get_enum[E: Enum](data: Mapping[str, Any], key: str, path: str, enum_cls: type[E]) -> E:
    value = data[key]
    where = join(path, key)
    if not isinstance(value, str):
        raise ContractError(where, "se esperaba texto")
    try:
        return enum_cls(value)
    except ValueError:
        options = ", ".join(m.value for m in enum_cls)
        raise ContractError(where, f"valor inválido, opciones: {options}") from None
