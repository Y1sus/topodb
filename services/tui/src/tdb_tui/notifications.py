# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Registro de notificaciones: aviso con hora y conexión, tope de 200, no leídos y texto de línea.
"""Sin Textual. El registro guarda todo; el aviso emergente es solo una vista recortada."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

CAP = 200
TOAST_WIDTH = 56
SEVERITIES = ("information", "warning", "error")
LABEL = {"information": "INFO", "warning": "AVISO", "error": "ERROR"}


@dataclass
class Notice:
    message: str
    severity: str
    title: str = ""
    at: float = field(default_factory=time.time)
    conn: str = ""
    read: bool = False
    private: bool = False  # surgió con producción de por medio: no se guarda en disco

    @property
    def full(self) -> str:
        return f"{self.title}: {self.message}" if self.title else self.message


def record(log: list[Notice], notice: Notice) -> None:
    """Agrega al registro y conserva solo las últimas `CAP`."""
    log.append(notice)
    if len(log) > CAP:
        del log[: len(log) - CAP]


def unread(log: list[Notice]) -> tuple[int, bool]:
    """(cuántas sin leer, si alguna es un error)."""
    pending = [n for n in log if not n.read]
    return len(pending), any(n.severity == "error" for n in pending)


def select(log: list[Notice], severity: str | None) -> list[Notice]:
    """Las más recientes primero; `severity` filtra (`None` = todas)."""
    return [n for n in reversed(log) if severity is None or n.severity == severity]


def clock(notice: Notice) -> str:
    return time.strftime("%H:%M:%S", time.localtime(notice.at))


def line(notice: Notice) -> str:
    """Una entrada para copiar: hora, severidad, conexión y texto completo."""
    where = f" [{notice.conn}]" if notice.conn else ""
    return f"{clock(notice)} {LABEL.get(notice.severity, notice.severity)}{where} {notice.full}"


def toast_text(notice: Notice, width: int = TOAST_WIDTH) -> str:
    """Una sola línea recortada para el aviso emergente (el texto completo queda en el registro)."""
    flat = " ".join(notice.full.split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"
