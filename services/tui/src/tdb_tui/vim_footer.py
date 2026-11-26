# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pie de teclas con el indicador del modo vim abajo a la derecha, junto a «palette».
from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import Footer, Static

TONES = ("normal", "insert", "visual", "replace", "command")


def tone_of(mode: str) -> str:
    return "visual" if mode == "V-LINE" else mode.lower()


class ModeBadge(Static):
    """Ancho fijo: cambiar de modo no mueve nada del pie."""

    def __init__(self, mode: str) -> None:
        super().__init__("", markup=False)
        self.mode = ""
        self.show(mode)

    def show(self, mode: str) -> None:
        self.mode = mode
        tone = tone_of(mode)
        for name in TONES:
            self.set_class(name == tone, f"-{name}")
        self.update(mode)

    def on_mount(self) -> None:
        self.call_after_refresh(self.align)

    def on_resize(self) -> None:
        self.align()

    def align(self) -> None:
        """Textual superpone los acoplados al mismo borde: se aparta el ancho de «palette»."""
        if self.parent is None:
            return
        palette = self.parent.query("FooterKey.-command-palette")
        width = palette.first().outer_size.width if palette else 0
        if self.styles.margin.right != width:
            self.styles.margin = (0, width, 0, 0)


class StatusFooter(Footer):
    """`Footer` de Textual más el indicador; vacío (modo normal) no ocupa sitio."""

    vim_mode = ""

    def compose(self) -> ComposeResult:
        yield from super().compose()
        # Acoplado: reserva su sitio y las ayudas de teclas no lo recortan en terminales angostas.
        if self.vim_mode:
            yield ModeBadge(self.vim_mode)

    def show_mode(self, mode: str) -> None:
        if mode == self.vim_mode:
            return
        self.vim_mode = mode
        badges = self.query(ModeBadge)
        if mode and badges:
            badges.first().show(mode)
        elif self.is_attached:
            self.refresh(recompose=True)  # recompone en su propio contexto (lo exige `data_bind`)
