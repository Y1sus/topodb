# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Error de configuración con archivo, línea y ruta del campo.
from __future__ import annotations


class ConfigError(ValueError):
    def __init__(self, file: str, line: int | None, path: str, message: str) -> None:
        self.file = file
        self.line = line
        self.path = path
        self.message = message
        super().__init__(str(self))

    def __str__(self) -> str:
        where = self.file
        if self.line is not None:
            where = f"{where}:{self.line}"
        parts = [p for p in (where, self.path) if p]
        return ": ".join([*parts, self.message])

    def located(self, file: str, line: int | None) -> ConfigError:
        return ConfigError(
            self.file or file, self.line if self.line is not None else line, self.path, self.message
        )


class ConfigChanged(ConfigError):
    """El archivo cambió en disco desde que se leyó; no se escribió nada."""
