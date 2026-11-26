# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Carga, validación y guardado atómico de connections.toml.
from __future__ import annotations

import contextlib
import os
import re
import tempfile
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import tomli_w
from tdb_contracts import (
    FORBIDDEN_KEYS,
    SCHEMA_VERSION,
    Connection,
    ContractError,
    Environment,
)

from tdb_config.backup import backup_once, fingerprint
from tdb_config.errors import ConfigChanged, ConfigError
from tdb_config.locate import locate
from tdb_config.lock import config_lock, ensure_dir
from tdb_config.migrate import migrate
from tdb_config.model import Config, validate

TOP_KEYS = frozenset({"schema_version", "environments", "connections"})
_SUFFIX_RE = re.compile(r"\s*\(at (?:line (\d+), column \d+|end of document)\)$")


def _check_forbidden(node: Any, path: str = "") -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            where = f"{path}.{key}" if path else str(key)
            if str(key).lower() in FORBIDDEN_KEYS:
                raise ConfigError("", None, where, "las contraseñas no se guardan, usa secret_ref")
            _check_forbidden(value, where)
    elif isinstance(node, list):
        for i, item in enumerate(node):
            _check_forbidden(item, f"{path}[{i}]")


def _build(data: dict[str, Any]) -> Config:
    _check_forbidden(data)
    for key in data:
        if key not in TOP_KEYS:
            raise ConfigError("", None, str(key), "campo desconocido")
    out: dict[str, tuple[Any, ...]] = {}
    for key, cls in (("environments", Environment), ("connections", Connection)):
        items = data.get(key, [])
        if not isinstance(items, list):
            raise ConfigError("", None, key, "se esperaba una lista de tablas")
        try:
            out[key] = tuple(cls.from_dict(item, f"{key}[{i}]") for i, item in enumerate(items))
        except ContractError as exc:
            raise ConfigError("", None, exc.path, exc.message) from None
    config = Config(environments=out["environments"], connections=out["connections"])
    validate(config)
    return config


def parse_toml(text: str, file: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        msg = str(exc)
        m = _SUFFIX_RE.search(msg)
        line = getattr(exc, "lineno", None) or (int(m.group(1)) if m and m.group(1) else None)
        if line is None and m:
            line = len(text.split("\n"))
        raise ConfigError(file, line, "", _SUFFIX_RE.sub("", msg)) from None


def loads(text: str, file: str = "connections.toml") -> Config:
    data = parse_toml(text, file)
    try:
        return _build(migrate(data))
    except ConfigError as err:
        raise err.located(file, locate(text, err.path) if err.path else None) from None


def read_text(path: Path) -> str | None:
    """Texto UTF-8 del archivo, o None si no existe."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ConfigError(path.name, None, "", f"no se pudo leer: {exc.strerror}") from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError(path.name, None, "", "el archivo no es UTF-8 válido") from exc


def load(path: Path | str) -> Config:
    path = Path(path)
    text = read_text(path)
    return Config() if text is None else loads(text, path.name)


def to_data(config: Config) -> dict[str, Any]:
    def item(obj: Environment | Connection) -> dict[str, Any]:
        d = obj.to_dict()
        d.pop("schema_version", None)
        return d

    data: dict[str, Any] = {"schema_version": SCHEMA_VERSION}
    if config.environments:
        data["environments"] = [item(e) for e in config.environments]
    if config.connections:
        data["connections"] = [item(c) for c in config.connections]
    return data


def dumps(config: Config) -> str:
    validate(config)
    return tomli_w.dumps(to_data(config))


def _fsync_dir(directory: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_atomic(path: Path, payload: str, *, backup: bool = False) -> None:
    """Escritura atómica (temporal en el mismo directorio + os.replace), modo 0600, con lock."""
    parent = path.parent
    tmp = ""
    try:
        created = not parent.exists()
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if created:
            parent.chmod(0o700)
        with config_lock(parent):
            if backup:
                backup_once(path)
            fd, tmp = tempfile.mkstemp(dir=parent, prefix=f".{path.name}.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                os.fchmod(fh.fileno(), 0o600)
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
            _fsync_dir(parent)
    except BaseException as exc:
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        if isinstance(exc, OSError):
            raise ConfigError(
                path.name, None, "", f"no se pudo guardar: {exc.strerror or exc}"
            ) from exc
        raise


def save(path: Path | str, config: Config, *, backup: bool = False) -> None:
    write_atomic(Path(path), dumps(config), backup=backup)


def check_expected(path: Path, expected: str | None) -> None:
    """ConfigChanged si la huella en disco no es `expected` (bajo el lock del llamador)."""
    if expected is not None and fingerprint(path) != expected:
        raise ConfigChanged(
            path.name,
            None,
            "",
            "el archivo cambió en disco desde que se leyó; recarga antes de guardar",
        )


def update(
    path: Path | str,
    change: Callable[[Config], Config],
    *,
    backup: bool = False,
    expected: str | None = None,
) -> Config:
    """Leer-modificar-escribir bajo lock: `change` recibe la config vigente en disco.

    Con `expected` (de `fingerprint`) lanza `ConfigChanged`, sin escribir, si el archivo cambió.
    """
    path = Path(path)
    ensure_dir(path.parent)
    with config_lock(path.parent):
        check_expected(path, expected)
        config = change(load(path))
        save(path, config, backup=backup)
    return config
