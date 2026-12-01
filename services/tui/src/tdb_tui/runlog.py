# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Registro de la ejecución en «Mensajes»: fecha, base, sentencia, avisos y duración, en literal.
"""Texto puro del registro por sentencia, como el panel inferior de DataGrip.

Todo lo ajeno (sentencia, base, avisos, errores) sale sin caracteres de control y con las
contraseñas de la sentencia enmascaradas con las mismas reglas del historial. Nada se guarda.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from tdb_history import redact_statement

from tdb_tui.model import literal_lines

SQL_MAX = 4000
NO_DATABASE = "(sin base)"
INDENT = "\n    "


def stamp_ms(at: datetime) -> str:
    return f"{at:%Y-%m-%d %H:%M:%S}.{at.microsecond // 1000:03d}"


def masked(sql: str) -> tuple[str, bool]:
    """(sentencia sin contraseñas, si hubo que enmascarar)."""
    return redact_statement(sql)


def _foreign(text: str) -> str:
    return literal_lines(text.strip()).replace("\n", INDENT)


def started_entry(at: datetime, database: str | None, sql: str) -> str:
    """`sql` ya viene enmascarada."""
    shown = sql.strip()
    if len(shown) > SQL_MAX:
        shown = f"{shown[:SQL_MAX]}… (+{len(shown) - SQL_MAX} caracteres)"
    base = literal_lines(database).replace("\n", " ") if database else NO_DATABASE
    return f"{stamp_ms(at)}  {base}> {_foreign(shown)}"


def finished_entry(
    at: datetime,
    tag: str,
    elapsed: float,
    *,
    error: str | None = None,
    warnings: Sequence[str] = (),
    rows_affected: int | None = None,
    rows: int | None = None,
    cancelled: bool = False,
    secret: bool = False,
) -> str:
    """Una línea por aviso y otra con «completada en N ms» o el error. `secret`: la sentencia
    llevaba contraseñas y el servidor podría repetirlas."""
    prefix = f"{stamp_ms(at)}  {tag} "

    def text(value: str) -> str:
        return _foreign(masked(value)[0] if secret else value)

    lines = [f"{prefix}aviso: {text(str(w))}" for w in warnings]
    took = f"{int(max(elapsed, 0.0) * 1000)} ms"
    if error and cancelled:
        lines.append(f"{prefix}cancelada tras {took}: {text(error)}")
    elif error:
        lines.append(f"{prefix}ERROR tras {took}: {text(error)}")
    else:
        count = ""
        if rows_affected is not None:
            count = f" · {rows_affected} filas afectadas"
        elif rows is not None and rows >= 0:
            count = f" · {rows} filas"
        lines.append(f"{prefix}completada en {took}{count}")
    return "\n".join(lines)
