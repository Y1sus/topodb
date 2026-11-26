# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Modelo puro de la vista de datos de tabla: pestaña, paginación, filtros y textos de estado.
"""Estado de una pestaña del panel de datos (sin Textual).

`TableTab` conserva tabla, base, el `TableSchema` de `table_info` (incluida la clave primaria),
la página, los filtros y el buffer de ediciones pendientes de la cuadrícula.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from tdb_contracts import Column, TableSchema

from tdb_tui.edit_model import EditBuffer, edit_block

PAGE_SIZES = (100, 200, 500, 1000)
DEFAULT_PAGE_SIZE = 200
_WHERE = re.compile(r"^\s*where\b\s*", re.IGNORECASE)
_ORDER = re.compile(r"^\s*order\s+by\b\s*", re.IGNORECASE)

STUB_LABEL = "Cargar datos"
STUB_STATUS = "sin cargar: clic en «Cargar datos», Enter o Recargar"

TabKey = tuple[str, "str | None", str]


def clean_where(text: str) -> str:
    """Quita espacios y un `WHERE` inicial opcional (el usuario escribe solo la condición)."""
    return _WHERE.sub("", text.strip(), count=1).strip()


def clean_order(text: str) -> str:
    return _ORDER.sub("", text.strip(), count=1).strip()


def page_window(page: int, size: int) -> tuple[int, int]:
    """(límite, desplazamiento) de la página `page`: pide una fila de más para saber si hay otra."""
    page = max(page, 0)
    return size + 1, page * size


def next_size(size: int) -> int:
    """Siguiente tamaño de página del ciclo 100 -> 200 -> 500 -> 1000 -> 100."""
    if size not in PAGE_SIZES:
        return DEFAULT_PAGE_SIZE
    return PAGE_SIZES[(PAGE_SIZES.index(size) + 1) % len(PAGE_SIZES)]


def range_text(offset: int, shown: int, has_next: bool, total: int | None = None) -> str:
    """`filas 201-400` (+ `de N` si se contó, + `hay más` si queda otra página)."""
    if shown <= 0:
        return "sin filas" if offset == 0 else f"sin filas desde {offset + 1}"
    text = f"filas {offset + 1}-{offset + shown}"
    if total is not None:
        text += f" de {total}"
    elif has_next:
        text += " (hay más)"
    return text


@dataclass
class TableTab:
    """Una tabla abierta en el panel de datos."""

    conn_id: str
    database: str | None
    table: str
    conn_name: str = ""
    is_view: bool = False
    schema: TableSchema | None = None
    where: str = ""
    order_by: str = ""
    page: int = 0
    page_size: int = DEFAULT_PAGE_SIZE
    columns: tuple[Column, ...] = ()
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    has_next: bool = False
    total: int | None = None
    loading: bool = False
    error: str = ""
    sql: str = ""
    generation: int = 0
    loaded: bool = False
    pending: bool = False  # filtros escritos y sin aplicar
    edits: EditBuffer = field(default_factory=EditBuffer)
    read_only: bool = False  # política del ambiente
    applying: bool = False  # Submit en curso
    mongo: bool = False
    stub: bool = False  # restaurada de session.toml: muestra «Cargar datos» y aún no consultó nada
    restored_pending: str = ""  # cambios pendientes guardados (JSON) que se reaplican al cargar
    edit_cancel: bool = False  # se pidió cancelar el envío en curso (`esc`)

    @property
    def key(self) -> TabKey:
        return (self.conn_id, self.database, self.table)

    @property
    def offset(self) -> int:
        return self.page * self.page_size

    @property
    def title(self) -> str:
        name = f"{self.database}.{self.table}" if self.database else self.table
        return f"{name} [{self.conn_name}]" if self.conn_name else name

    @property
    def primary_key(self) -> tuple[str, ...]:
        return self.schema.primary_key if self.schema is not None else ()

    def edit_state(self) -> tuple[tuple[str, ...], str]:
        """(columnas de la clave, motivo de solo lectura); sin motivo, la cuadrícula se edita."""
        return edit_block(
            self.schema,
            tuple(c.name for c in self.columns),
            is_view=self.is_view,
            read_only=self.read_only,
        )

    @property
    def view_rows(self) -> int:
        """Filas visibles: las cargadas más las nuevas aún sin enviar."""
        return len(self.rows) + len(self.edits.inserts)

    def value_at(self, row: int, col: int) -> Any:
        """Valor efectivo de una celda: el pendiente si lo hay y, si no, el cargado."""
        n = len(self.rows)
        name = self.columns[col].name
        if row >= n:
            return self.edits.inserts[row - n].get(name)
        pending = self.edits.updates.get(row)
        if pending and name in pending:
            return pending[name]
        return self.rows[row][col]

    def window(self) -> tuple[int, int]:
        return page_window(self.page, self.page_size)

    def set_page_rows(self, columns: tuple[Column, ...], rows: list[tuple[Any, ...]]) -> None:
        """Guarda la página recibida (pidió `size + 1`): la fila extra solo marca `has_next`."""
        self.columns = columns
        self.has_next = len(rows) > self.page_size
        self.rows = list(rows[: self.page_size])
        self.loaded = True
        self.error = ""
        self.edits.clear()  # los índices pendientes ya no corresponden a la página nueva

    def status(self) -> str:
        if self.stub:
            return STUB_STATUS
        if self.applying:
            return "aplicando cambios…"
        if self.loading:
            return "cargando…"
        if self.error:
            return f"error: {self.error}"
        if not self.loaded:
            return "sin datos"
        return (
            f"{range_text(self.offset, len(self.rows), self.has_next, self.total)}"
            f" | pág {self.page + 1} | {self.page_size} por página"
        )

    def can_prev(self) -> bool:
        return self.page > 0 and not self.loading and not self.stub

    def can_next(self) -> bool:
        return self.has_next and not self.loading and not self.stub
