# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Errores del importador: mensajes claros, sin hosts, usuarios ni secretos.
from __future__ import annotations

import builtins


class ImporterError(Exception):
    """Error controlado del importador (entrada ilegible o conflicto al escribir)."""


class DataGripFileError(ImporterError):
    """Un archivo de DataGrip falta, no se puede leer o no es XML seguro."""


class ImportError(ImporterError, builtins.ImportError):  # noqa: A001
    """La importación se aborta para no sobrescribir configuración existente."""
