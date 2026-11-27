# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Última barrera: ningún control ni marca bidi de un dato llega a la terminal al pintar.
"""Textual y Rich dejan pasar ESC, DEL, C1 y bidi. El filtro los quita de todo widget (árbol,
editor, pestañas, avisos, modales). Ninguno ocupa celda, así que la disposición no cambia; donde
conviene verlos (cuadrículas) `model.visible_text` los sustituye antes por un marcador."""

from __future__ import annotations

from rich.segment import Segment
from textual.color import Color
from textual.filter import LineFilter

from tdb_tui.model import UNSAFE_RE


class ControlFilter(LineFilter):
    def apply(self, segments: list[Segment], background: Color) -> list[Segment]:
        search = UNSAFE_RE.search
        if not any(search(s.text) for s in segments if not s.control):
            return segments
        return [s if s.control else Segment(UNSAFE_RE.sub("", s.text), s.style) for s in segments]


CONTROL_FILTER = ControlFilter()
