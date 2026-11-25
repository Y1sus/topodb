# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Bloqueo advisory (fcntl.flock) del directorio de configuración, con timeout y reentrante por hilo.
from __future__ import annotations

import contextlib
import fcntl
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from tdb_config.errors import ConfigError

LOCK_FILE = ".tdb.lock"
DEFAULT_TIMEOUT = 5.0
POLL_INTERVAL = 0.01

_held = threading.local()


def _counts() -> dict[str, int]:
    if not hasattr(_held, "counts"):
        _held.counts = {}
    return _held.counts


def _acquire(fd: int, timeout: float) -> bool:
    deadline = time.monotonic() + max(timeout, 0.0)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_INTERVAL)


def ensure_dir(directory: Path) -> None:
    """Crea el directorio con 0700 si falta; error de E/S como `ConfigError`."""
    try:
        created = not directory.exists()
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if created:
            directory.chmod(0o700)
    except OSError as exc:
        raise ConfigError(
            directory.name, None, "", f"no se pudo crear el directorio: {exc.strerror or exc}"
        ) from exc


@contextlib.contextmanager
def config_lock(directory: Path | str, timeout: float = DEFAULT_TIMEOUT) -> Iterator[None]:
    """Exclusión mutua entre hilos y procesos sobre `directory/.tdb.lock`.

    Reentrante en el mismo hilo. Se libera siempre al salir (también ante excepción).
    Si no se obtiene en `timeout` segundos lanza `ConfigError`. El directorio debe existir.
    """
    directory = Path(directory)
    key = os.path.realpath(directory)
    counts = _counts()
    if counts.get(key, 0) > 0:
        counts[key] += 1
        try:
            yield
        finally:
            counts[key] -= 1
        return
    ensure_dir(directory)
    try:
        fd = os.open(directory / LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise ConfigError(
            LOCK_FILE, None, "", f"no se pudo abrir el bloqueo: {exc.strerror or exc}"
        ) from exc
    try:
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o600)
        if not _acquire(fd, timeout):
            raise ConfigError(
                LOCK_FILE,
                None,
                "",
                f"otra instancia de tdb está escribiendo la configuración (esperé {timeout:g} s)",
            )
        counts[key] = 1
        try:
            yield
        finally:
            del counts[key]
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
