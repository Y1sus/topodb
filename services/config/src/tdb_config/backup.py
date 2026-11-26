# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Copia .bak de la primera escritura de cada proceso y huella del contenido (cambios externos).
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from tdb_config.errors import ConfigError
from tdb_config.lock import config_lock, ensure_dir

_done: set[str] = set()


def fingerprint(path: Path | str) -> str:
    """SHA-256 del contenido; un archivo inexistente tiene la huella del contenido vacío."""
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        data = b""
    except OSError as exc:
        raise ConfigError(Path(path).name, None, "", f"no se pudo leer: {exc.strerror}") from exc
    return hashlib.sha256(data).hexdigest()


def backup_once(path: Path | str) -> Path | None:
    """Copia 0600 a `<archivo>.bak` (o `.bak.N` si ya existe) la primera vez que el proceso lo pide.

    Devuelve la ruta creada, o None si ya se hizo en este proceso o el archivo no existe.
    """
    path = Path(path)
    key = os.path.realpath(path)
    ensure_dir(path.parent)
    with config_lock(path.parent):
        if key in _done:
            return None
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            _done.add(key)
            return None
        except OSError as exc:
            raise ConfigError(path.name, None, "", f"no se pudo leer: {exc.strerror}") from exc
        n = 0
        while True:
            target = path.with_name(f"{path.name}.bak" + (f".{n}" if n else ""))
            try:
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                n += 1
                continue
            except OSError as exc:
                raise ConfigError(
                    path.name, None, "", f"no se pudo crear la copia .bak: {exc.strerror}"
                ) from exc
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            _done.add(key)
            return target
