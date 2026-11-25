# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Lectura segura de XML de DataGrip con defusedxml (sin DTD, entidades ni externos).
from __future__ import annotations

from pathlib import Path
from typing import Any

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import ParseError, fromstring

from tdb_importer.errors import DataGripFileError

MAX_BYTES = 32 * 1024 * 1024


def parse_xml(path: Path) -> Any:
    label = path.name
    try:
        if path.stat().st_size > MAX_BYTES:
            raise DataGripFileError(f"{label}: archivo demasiado grande")
        data = path.read_bytes()
    except FileNotFoundError:
        raise DataGripFileError(f"{label}: no existe") from None
    except OSError as exc:
        raise DataGripFileError(f"{label}: no se pudo leer ({exc.strerror or 'error'})") from None
    try:
        return fromstring(data, forbid_dtd=True)
    except DefusedXmlException:
        raise DataGripFileError(f"{label}: DTD o entidades externas no permitidas") from None
    except ParseError as exc:
        raise DataGripFileError(f"{label}: XML mal formado ({exc})") from None
    except (ValueError, UnicodeError):
        raise DataGripFileError(f"{label}: XML ilegible") from None


def text_of(parent: Any, tag: str) -> str:
    return (parent.findtext(tag) or "").strip()
