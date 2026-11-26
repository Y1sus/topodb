# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tema de la tui: paleta Catppuccin, contraste WCAG, colores de ambiente, resaltado e iconos.
"""Única fuente de colores literales de la tui (`test_tui_theme` lo vigila).

Los CSS solo usan variables del tema (`$surface`, `$primary`, `$tdb-*`...). Aquí se calculan las
variables `tdb-*` de cada tema con `ensure_contrast`, de modo que todo texto cumpla WCAG 4.5:1
sobre los fondos donde se pinta, también en latte. `theme.toml` es opcional y cae a los valores
de fábrica ante cualquier error, igual que `keymap.toml`.
"""

from __future__ import annotations

import colorsys
import contextlib
import os
import re
import tomllib
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from rich.style import Style
from tdb_config import ConfigError
from textual._text_area_theme import TextAreaTheme
from textual.color import Color
from textual.theme import Theme
from textual.widgets import TextArea

DEFAULT_THEME = "catppuccin-mocha"
CATPPUCCIN = ("catppuccin-mocha", "catppuccin-macchiato", "catppuccin-frappe", "catppuccin-latte")
THEME_FILE = "theme.toml"
ICON_MODES = ("unicode", "ascii")
EDITOR_MODES = ("normal", "vim")
ICONS_ENV = "TDB_ICONS"
MIN_CONTRAST = 4.5

NEUTRAL = "#888888"
PROD_FALLBACK = "#cc2222"
FALLBACK_BG = "#1e1e2e"
FALLBACK_FG = "#cdd6f4"

# Paletas oficiales Catppuccin (solo los tonos que usa la tui).
FLAVORS: dict[str, dict[str, str]] = {
    "catppuccin-mocha": {
        "red": "#f38ba8", "teal": "#94e2d5", "pink": "#f5c2e7",
        "rosewater": "#f5e0dc", "mauve": "#cba6f7", "green": "#a6e3a1", "peach": "#fab387",
        "sky": "#89dceb", "blue": "#89b4fa", "yellow": "#f9e2af", "maroon": "#eba0ac",
        "lavender": "#b4befe", "overlay": "#9399b2",
    },
    "catppuccin-macchiato": {
        "red": "#ed8796", "teal": "#8bd5ca", "pink": "#f5bde6",
        "rosewater": "#f4dbd6", "mauve": "#c6a0f6", "green": "#a6da95", "peach": "#f5a97f",
        "sky": "#91d7e3", "blue": "#8aadf4", "yellow": "#eed49f", "maroon": "#ee99a0",
        "lavender": "#b7bdf8", "overlay": "#939ab7",
    },
    "catppuccin-frappe": {
        "red": "#e78284", "teal": "#81c8be", "pink": "#f4b8e4",
        "rosewater": "#f2d5cf", "mauve": "#ca9ee6", "green": "#a6d189", "peach": "#ef9f76",
        "sky": "#99d1db", "blue": "#8caaee", "yellow": "#e5c890", "maroon": "#ea999c",
        "lavender": "#babbf1", "overlay": "#949cbb",
    },
    "catppuccin-latte": {
        "red": "#d20f39", "teal": "#179299", "pink": "#ea76cb",
        "rosewater": "#dc8a78", "mauve": "#8839ef", "green": "#40a02b", "peach": "#fe640b",
        "sky": "#04a5e5", "blue": "#1e66f5", "yellow": "#df8e1d", "maroon": "#e64553",
        "lavender": "#7287fd", "overlay": "#7c7f93",
    },
}  # fmt: skip

# Colores de sintaxis publicados por otros temas: sin ellos salían de los roles de la interfaz.
SYNTAX_PALETTES: dict[str, dict[str, str]] = {
    "dracula": {
        "keyword": "#ff79c6", "string": "#f1fa8c", "number": "#bd93f9", "comment": "#6272a4",
        "function": "#50fa7b", "operator": "#ff79c6", "type": "#8be9fd", "builtin": "#8be9fd",
        "field": "#ffb86c", "punct": "#f8f8f2",
    },
    "tokyo-night": {
        "keyword": "#bb9af7", "string": "#9ece6a", "number": "#ff9e64", "comment": "#565f89",
        "function": "#7aa2f7", "operator": "#89ddff", "type": "#2ac3de", "builtin": "#f7768e",
        "field": "#73daca", "punct": "#a9b1d6",
    },
    "nord": {
        "keyword": "#81a1c1", "string": "#a3be8c", "number": "#b48ead", "comment": "#616e88",
        "function": "#88c0d0", "operator": "#81a1c1", "type": "#8fbcbb", "builtin": "#8fbcbb",
        "field": "#d8dee9", "punct": "#eceff4",
    },
    "gruvbox": {
        "keyword": "#fb4934", "string": "#b8bb26", "number": "#d3869b", "comment": "#928374",
        "function": "#8ec07c", "operator": "#fe8019", "type": "#fabd2f", "builtin": "#fe8019",
        "field": "#83a598", "punct": "#ebdbb2",
    },
}  # fmt: skip

ANSI_VARIABLES = {
    "tdb-muted": "ansi_default",
    "tdb-ok": "ansi_green",
    "tdb-warn": "ansi_yellow",
    "tdb-orange": "ansi_bright_yellow",
    "tdb-bad": "ansi_red",
    "tdb-info": "ansi_blue",
    "tdb-on-primary": "ansi_black",
    "tdb-on-danger": "ansi_black",
    "input-selection-background": "ansi_cyan",
    "input-selection-foreground": "ansi_black",
    "footer-background": "transparent",
    "footer-foreground": "ansi_default",
    "footer-item-background": "transparent",
    "footer-key-foreground": "ansi_blue",
    "footer-key-background": "transparent",
    "footer-description-foreground": "ansi_default",
    "footer-description-background": "transparent",
}
TDB_VARIABLES = tuple(ANSI_VARIABLES)

WHITE = Color(255, 255, 255)
BLACK = Color(0, 0, 0)

# --------------------------------------------------------------------------- color y contraste


def _channel(v: int) -> float:
    s = v / 255
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def luminance(c: Color) -> float:
    return 0.2126 * _channel(c.r) + 0.7152 * _channel(c.g) + 0.0722 * _channel(c.b)


def contrast(fg: Color, bg: Color) -> float:
    """Razón WCAG; el texto con transparencia se mezcla antes con el fondo."""
    bg = bg.with_alpha(1)
    if fg.a < 1:
        fg = bg.blend(fg.with_alpha(1), fg.a)
    hi, lo = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _worst(fg: Color, bgs: Sequence[Color]) -> float:
    return min(contrast(fg, b) for b in bgs)


def _distance(a: Color, b: Color) -> int:
    return abs(a.r - b.r) + abs(a.g - b.g) + abs(a.b - b.b)


def mix(a: Color, b: Color, amount: float) -> Color:
    """`a` con `amount` (0 a 1) de `b`."""
    return a.with_alpha(1).blend(b.with_alpha(1), amount)


def ensure_contrast(fg: Color, bgs: Color | Sequence[Color], ratio: float = MIN_CONTRAST) -> Color:
    """Acerca `fg` a blanco o negro (conserva el matiz) hasta cumplir `ratio` con todos los fondos.

    Devuelve `fg` intacto si ya cumple; si ningún extremo alcanza `ratio`, el de mayor contraste.
    """
    targets = [bgs] if isinstance(bgs, Color) else list(bgs)
    fg = fg.with_alpha(1)
    if _worst(fg, targets) >= ratio:
        return fg
    passing: list[Color] = []
    for extreme in (WHITE, BLACK):
        for step in range(1, 101):
            cand = mix(fg, extreme, step / 100)
            if _worst(cand, targets) >= ratio:
                passing.append(cand)
                break
    if passing:
        return min(passing, key=lambda c: _distance(fg, c))
    return max((WHITE, BLACK), key=lambda c: _worst(c, targets))


def readable_on(bg: Color, candidates: Iterable[Color] = ()) -> Color:
    """Mejor texto sobre `bg` entre `candidates`, blanco y negro (siempre alcanza 4.5:1)."""
    pool = [c.with_alpha(1) for c in candidates] + [BLACK, WHITE]
    for cand in pool:
        if contrast(cand, bg) >= MIN_CONTRAST:
            return cand
    return max(pool, key=lambda c: contrast(c, bg))


def resolve(value: str, background: Color) -> Color:
    """Valor de variable de Textual a color: acepta `auto N%`, `#hex`, `color N%` y nombres."""
    text = value.strip()
    parts = text.split()
    alpha = 1.0
    if len(parts) == 2 and parts[1].endswith("%"):
        alpha = float(parts[1][:-1]) / 100
        text = parts[0]
    if text == "auto":
        return background.get_contrast_text(alpha)
    color = Color.parse(text)
    return color.with_alpha(color.a * alpha) if alpha < 1 else color


def blend_over(fg: Color, bg: Color) -> Color:
    bg = bg.with_alpha(1)
    return bg.blend(fg.with_alpha(1), fg.a) if fg.a < 1 else fg.with_alpha(1)


# --------------------------------------------------------------------------- capas del tema

# (fondo del contenido, fondo del lateral y huecos, barras y selección) tal como los publica
# cada tema para editores. Textual pinta el contenido un escalón más claro que el original.
CANONICAL_LAYERS: dict[str, tuple[str, str, str]] = {
    "catppuccin-mocha": ("#1e1e2e", "#181825", "#313244"),
    "catppuccin-macchiato": ("#24273a", "#1e2030", "#363a4f"),
    "catppuccin-frappe": ("#303446", "#292c3c", "#414559"),
    "catppuccin-latte": ("#eff1f5", "#e6e9ef", "#ccd0da"),
    "dracula": ("#282a36", "#21222c", "#44475a"),
    "tokyo-night": ("#1a1b26", "#16161e", "#292e42"),
}
SIDE_SHADE_DARK, SIDE_SHADE_LIGHT = 0.18, 0.04


def canonical_theme(theme: Theme) -> Theme:
    """El tema con el contenido sobre su fondo original.

    Sin capas publicadas: el fondo del tema pasa al contenido, su superficie a barras y selección
    y el lateral es el fondo oscurecido. Los temas ANSI o sin colores propios no cambian.
    """
    layers = CANONICAL_LAYERS.get(theme.name)
    if layers is None:
        if theme.ansi or not theme.background or not theme.surface:
            return theme
        base = Color.parse(theme.background)
        shade = SIDE_SHADE_DARK if theme.dark else SIDE_SHADE_LIGHT
        layers = (base.hex6, mix(base, BLACK, shade).hex6, theme.surface)
    content, side, bar = layers
    return replace(theme, surface=content, background=side, panel=bar)


def patch_sql_highlight(area: TextArea) -> None:
    """El resaltado SQL de Textual usa `%d` (clases de Lua): los números salían como texto."""
    query = area._get_builtin_highlight_query("sql")
    for lua, regex in (
        ('"^[-+]?%d+$"', r'"^[-+]?\\d+$"'),
        ('"^[-+]?%d*\\.%d*$"', r'"^[-+]?\\d*\\.\\d*$"'),
    ):
        query = query.replace(lua, regex)
    text_rule = r'((literal) @string (#not-match? @string "^[-+]?(\\d+(\\.\\d*)?|\\.\\d+)$"))'
    area.update_highlight_query("sql", query.replace("\n(literal) @string\n", f"\n{text_rule}\n"))


# --------------------------------------------------------------------------- paleta del tema


@dataclass(frozen=True)
class Palette:
    """Colores resueltos del tema activo."""

    name: str
    dark: bool
    background: Color
    surface: Color
    panel: Color
    text: Color
    primary: Color
    secondary: Color
    success: Color
    warning: Color
    error: Color
    accent: Color

    @property
    def backgrounds(self) -> tuple[Color, Color, Color]:
        return (self.background, self.surface, self.panel)

    def role(self, role: str) -> Color:
        return {"ok": self.success, "warn": self.warning, "bad": self.error}.get(role, self.text)


def palette_of(theme: Theme) -> Palette:
    """Paleta resuelta; los temas ANSI (sin colores propios) usan una paleta neutra."""
    base = Color.parse(FALLBACK_BG)
    if theme.ansi:
        fg = Color.parse(FALLBACK_FG)
        return Palette(theme.name, theme.dark, base, base, base, fg, fg, fg, fg, fg, fg, fg)
    v = theme.to_color_system().generate()
    bg = blend_over(resolve(v["background"], base), base)

    def get(key: str, over: Color) -> Color:
        return blend_over(resolve(v[key], over), over)

    surface, panel = get("surface", bg), get("panel", bg)
    return Palette(
        theme.name,
        theme.dark,
        bg,
        surface,
        panel,
        get("foreground", surface),
        get("primary", bg),
        get("secondary", bg),
        get("success", bg),
        get("warning", bg),
        get("error", bg),
        get("accent", bg),
    )


def tdb_variables(theme: Theme) -> dict[str, str]:
    """Variables `tdb-*`: texto con 4.5:1 sobre fondo y superficie (muted, también panel)."""
    if theme.ansi:
        return dict(ANSI_VARIABLES)
    pal = palette_of(theme)
    editor_bgs = (cursor_line_bg(pal), statement_bg(pal))
    bgs = (*pal.backgrounds, *editor_bgs)
    cards = (pal.background, pal.surface, pal.panel, *editor_bgs)
    flavor = FLAVORS.get(theme.name)
    orange = Color.parse(flavor["peach"]) if flavor else mix(pal.warning, pal.error, 0.5)
    out = {
        "tdb-muted": ensure_contrast(mix(pal.text, pal.surface, 0.4), bgs),
        "tdb-ok": ensure_contrast(pal.success, cards),
        "tdb-warn": ensure_contrast(pal.warning, cards),
        "tdb-orange": ensure_contrast(orange, cards),
        "tdb-bad": ensure_contrast(pal.error, cards),
        "tdb-info": ensure_contrast(pal.primary, cards),
        "tdb-on-primary": readable_on(pal.primary, [pal.background, pal.text]),
        "tdb-on-danger": readable_on(pal.error, [pal.background, pal.text]),
    }
    colors = {k: c.hex6 for k, c in out.items()}
    return {
        **colors,
        "input-selection-background": selection_bg(pal).hex6,
        "input-selection-foreground": pal.text.hex6,
        **scrollbar_variables(theme, pal),
        "block-cursor-foreground": colors["tdb-on-primary"],
        "block-cursor-background": pal.primary.hex6,
        "block-cursor-blurred-foreground": pal.text.hex6,
        "block-cursor-blurred-background": pal.panel.hex6,
        "block-hover-background": pal.panel.hex6,
        "footer-background": pal.surface.hex6,
        "footer-foreground": pal.text.hex6,
        "footer-item-background": pal.surface.hex6,
        "footer-key-foreground": colors["tdb-info"],
        "footer-key-background": pal.surface.hex6,
        "footer-description-foreground": colors["tdb-muted"],
        "footer-description-background": pal.surface.hex6,
    }


def scrollbar_variables(theme: Theme, pal: Palette) -> dict[str, str]:
    """Scrollbars: pista surface, pulgar overlay y lavender al pasar el ratón (Catppuccin)."""
    flavor = FLAVORS.get(theme.name)
    thumb = Color.parse(flavor["overlay"]) if flavor else mix(pal.text, pal.surface, 0.5)
    hover = Color.parse(flavor["lavender"]) if flavor else pal.primary
    track = pal.surface.hex6
    return {
        "scrollbar-background": track,
        "scrollbar-background-hover": track,
        "scrollbar-background-active": track,
        "scrollbar-corner-color": track,
        "scrollbar": thumb.hex6,
        "scrollbar-hover": hover.hex6,
        "scrollbar-active": hover.hex6,
    }


def selection_bg(pal: Palette) -> Color:
    """Fondo de selección con matiz del primario y el texto del tema legible encima (4.5:1)."""
    amount = 0.35
    while amount > 0.02:
        cand = mix(pal.background, pal.primary, amount)
        if contrast(pal.text, cand) >= MIN_CONTRAST:
            return cand
        amount -= 0.03
    return pal.panel


# --------------------------------------------------------------------------- ambiente


def env_role(name: str, policy: str, production: bool) -> str | None:
    """Rol de color de un ambiente sin color propio: ok (verde), warn (amarillo), bad (rojo)."""
    text = f"{name} {policy}".lower()
    if production or "prod" in text:
        return "bad"
    if any(k in text for k in ("dev", "stag", "qa", "test")):
        return "warn"
    if "local" in text:
        return "ok"
    return None


def has_own_color(raw: str | None) -> bool:
    """Un color es propio si se puede leer y no es el gris neutro de relleno."""
    if not raw:
        return False
    try:
        return Color.parse(raw).hex6.lower() != NEUTRAL
    except Exception:  # noqa: BLE001
        return False


ACCENT_ROLES = ("red", "peach", "yellow", "green", "teal", "blue", "mauve", "pink")
SNAP_HUE = 35.0
SNAP_SATURATION = 0.5
MIN_SATURATION = 0.12
BLEND_OWN, BLEND_DESAT = 0.7, 0.8


def _accents(pal: Palette) -> list[Color]:
    """Acentos del tema activo; fuera de Catppuccin, los roles de la paleta."""
    flavor = FLAVORS.get(pal.name)
    if flavor:
        return [Color.parse(flavor[k]) for k in ACCENT_ROLES]
    return [pal.error, pal.warning, pal.success, pal.primary, pal.secondary, pal.accent]


def _hls(c: Color) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(c.r / 255, c.g / 255, c.b / 255)


def harmonize_color(color: Color, pal: Palette) -> Color:
    """Lleva un color configurado a la paleta del tema (determinista).

    Saturado o a menos de 35 grados de tono de un acento: ese acento. En otro caso, 70 % del
    color con la saturación a 80 % y 30 % del fondo del tema. Grises (sin tono) solo se mezclan.
    """
    h, light, sat = _hls(color)
    if sat >= MIN_SATURATION:
        best, gap = min(
            ((a, min(abs(_hls(a)[0] - h), 1 - abs(_hls(a)[0] - h)) * 360) for a in _accents(pal)),
            key=lambda pair: pair[1],
        )
        if sat >= SNAP_SATURATION or gap <= SNAP_HUE:
            return best.with_alpha(1)
    r, g, b = colorsys.hls_to_rgb(h, light, sat * BLEND_DESAT)
    softened = Color(round(r * 255), round(g * 255), round(b * 255))
    return mix(pal.background, softened, BLEND_OWN)


def env_base(raw: str | None, role: str | None, pal: Palette, harmonize: bool = True) -> Color:
    """Color base: el propio del ambiente (armonizado), o el del rol en el tema, o el neutro."""
    if has_own_color(raw):
        own = Color.parse(raw or NEUTRAL)
        return harmonize_color(own, pal) if harmonize else own
    return pal.role(role) if role else mix(pal.text, pal.surface, 0.4)


def env_text(raw: str | None, role: str | None, pal: Palette, harmonize: bool = True) -> str:
    """Color de texto del ambiente legible sobre fondo, superficie y panel."""
    return ensure_contrast(env_base(raw, role, pal, harmonize), pal.backgrounds).hex6


def env_badge(
    raw: str | None, role: str | None, pal: Palette, harmonize: bool = True
) -> tuple[str, str]:
    """(fondo, texto) de una insignia del ambiente; el par cumple 4.5:1."""
    bg = env_base(raw, role, pal, harmonize)
    fg = readable_on(bg, [pal.background, pal.text])
    return bg.hex6, fg.hex6


def badge_text(background: str, pal: Palette) -> str:
    """Texto legible sobre un fondo de insignia dado."""
    return readable_on(Color.parse(background), [pal.background, pal.text]).hex6


# --------------------------------------------------------------------------- resaltado


def cursor_line_bg(pal: Palette) -> Color:
    return mix(pal.surface, pal.text, 0.05)


def statement_bg(pal: Palette) -> Color:
    """Fondo sutil de la sentencia a ejecutar: más oscuro que la superficie (claro: matiz primario).

    En oscuro oscurecer mantiene el contraste de los colores oficiales de Catppuccin (>= 4.5).
    """
    if pal.dark:
        return mix(pal.surface, BLACK, 0.3)
    return mix(pal.surface, pal.primary, 0.06)


def cursor_statement_bg(pal: Palette) -> Color:
    """Línea del cursor dentro de la sentencia a ejecutar: punto medio entre ambos fondos."""
    return mix(statement_bg(pal), cursor_line_bg(pal), 0.5)


def syntax_colors(theme: Theme, pal: Palette) -> dict[str, Color]:
    """Colores por rol de sintaxis, ya con contraste suficiente sobre el fondo del editor."""
    flavor = FLAVORS.get(theme.name)
    if flavor:
        raw = {
            "keyword": flavor["mauve"], "string": flavor["green"], "number": flavor["peach"],
            "comment": flavor["overlay"], "function": flavor["blue"], "operator": flavor["sky"],
            "type": flavor["yellow"], "builtin": flavor["maroon"], "field": flavor["lavender"],
            "punct": flavor["overlay"],
        }  # fmt: skip
        colors = {k: Color.parse(v) for k, v in raw.items()}
    elif theme.name in SYNTAX_PALETTES:
        colors = {k: Color.parse(v) for k, v in SYNTAX_PALETTES[theme.name].items()}
    else:
        dim = mix(pal.text, pal.surface, 0.4)
        colors = {
            "keyword": pal.secondary, "string": pal.success, "number": pal.accent,
            "comment": dim, "function": pal.primary, "operator": mix(pal.primary, pal.text, 0.5),
            "type": pal.warning, "builtin": pal.error, "field": mix(pal.secondary, pal.text, 0.5),
            "punct": dim,
        }  # fmt: skip
    bgs = (pal.surface, cursor_line_bg(pal), statement_bg(pal))
    return {k: ensure_contrast(c, bgs) for k, c in colors.items()}


# Capturas de los highlights SQL y JavaScript de Textual sin estilo propio a propósito.
IGNORED_CAPTURES = frozenset({"spell", "embedded", "variable"})

CAPTURE_ROLE: dict[str, tuple[str, bool, bool]] = {
    # captura: (rol de color, negrita, cursiva)
    "keyword": ("keyword", True, False),
    "keyword.operator": ("keyword", True, False),
    "conditional": ("keyword", True, False),
    "storageclass": ("keyword", True, False),
    "type.qualifier": ("keyword", True, False),
    "string": ("string", False, False),
    "string.special": ("string", False, False),
    "number": ("number", False, False),
    "float": ("number", False, False),
    "boolean": ("number", False, False),
    "constant": ("number", False, False),
    "comment": ("comment", False, True),
    "function": ("function", False, False),
    "function.call": ("function", False, False),
    "function.method": ("function", False, False),
    "function.builtin": ("function", True, False),
    "operator": ("operator", False, False),
    "type": ("type", False, False),
    "type.builtin": ("type", False, False),
    "constructor": ("type", False, False),
    "constant.builtin": ("builtin", False, False),
    "variable.builtin": ("builtin", False, True),
    "property": ("field", False, False),
    "field": ("field", False, False),
    "attribute": ("field", False, False),
    "parameter": ("builtin", False, False),
    "punctuation.bracket": ("punct", False, False),
    "punctuation.delimiter": ("punct", False, False),
    "punctuation.special": ("punct", False, False),
}


def text_area_theme(theme: Theme) -> TextAreaTheme:
    """Tema del editor (SQL y JavaScript) con la paleta del tema activo; el fondo lo pone el CSS."""
    pal = palette_of(theme)
    colors = syntax_colors(theme, pal)
    flavor = FLAVORS.get(theme.name)
    cursor = Color.parse(flavor["rosewater"]) if flavor else pal.text
    accent = Color.parse(flavor["mauve"]) if flavor else pal.secondary
    line = cursor_line_bg(pal)
    gutter = ensure_contrast(mix(pal.text, pal.surface, 0.45), (pal.surface, line))
    return TextAreaTheme(
        name=f"tdb-{theme.name}",
        cursor_style=Style(
            color=readable_on(cursor, [pal.surface, pal.text]).hex6, bgcolor=cursor.hex6
        ),
        cursor_line_style=Style(bgcolor=line.hex6),
        gutter_style=Style(color=gutter.hex6, bgcolor=pal.surface.hex6),
        cursor_line_gutter_style=Style(color=colors["keyword"].hex6, bgcolor=line.hex6, bold=True),
        selection_style=Style(bgcolor=mix(pal.surface, accent, 0.35).hex6),
        bracket_matching_style=Style(bgcolor=mix(pal.surface, accent, 0.25).hex6, bold=True),
        syntax_styles={
            cap: Style(color=colors[role].hex6, bold=bold, italic=italic)
            for cap, (role, bold, italic) in CAPTURE_ROLE.items()
        },
    )


def insert_theme(base: TextAreaTheme) -> TextAreaTheme:
    """Variante para Insert del modo vim: cursor subrayado (TextArea no tiene cursor de barra)."""
    cursor = base.cursor_style.bgcolor if base.cursor_style else None
    return replace(
        base,
        name=f"{base.name}-insert",
        cursor_style=Style(color=cursor, underline=True, bold=True),
    )


# --------------------------------------------------------------------------- iconos

ICONS: dict[str, tuple[str, str]] = {
    # nombre: (unicode, ascii)
    "run": ("▶", ">"),
    "lock": ("◆", "#"),
    "warn": ("▲", "!"),
    "block": ("■", "x"),
    "help": ("?", "?"),
    "history": ("≡", "="),
    "export": ("↗", "^"),
    "diff": ("⇄", "<>"),
    "db": ("◉", "o"),
    "quit": ("⏻", "q"),
    "theme": ("◐", "*"),
    "info": ("●", "*"),
    "ask": ("?", "?"),
    "prev": ("◂", "<"),
    "next": ("▸", ">"),
    "table": ("▦", "T"),
    "view": ("◫", "V"),
    "pk": ("⚷", "PK"),
    "fk": ("↪", "FK"),
    "col": ("▪", "-"),
    "keys": ("⚿", "K"),
    "index": ("≣", "I"),
    "refresh": ("⟳", "R"),
    "close": ("×", "x"),
    "console": ("❯", ">"),
    "inbox": ("☰", "N"),
    "focus": ("▌", ">"),
    "mark-ok": ("✓", "v"),
    "mark-err": ("✗", "x"),
    "mark-warn": ("⚠", "!"),
    "mark-cancel": ("⊘", "-"),
    "mark-block": ("🛡", "#"),
    "mark-queue": ("●", "."),
    "side-hide": ("⇤", "<"),
    "side-show": ("⇥", ">"),
}

SPINNER_FRAMES = {"unicode": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", "ascii": "|/-\\"}


def spinner_frame(tick: int, mode: str = "unicode") -> str:
    frames = SPINNER_FRAMES.get(mode, SPINNER_FRAMES["unicode"])
    return frames[tick % len(frames)]


def icon(name: str, mode: str = "unicode") -> str:
    pair = ICONS.get(name, ("", ""))
    return pair[1] if mode == "ascii" else pair[0]


# --------------------------------------------------------------------------- theme.toml


NOTIFY_MODES = ("quiet", "normal", "verbose")
NOTIFY_POSITIONS = ("bottom-right", "bottom-left", "top-right", "top-left")
NOTIFY_TIMEOUTS = {
    "timeout_info": "information",
    "timeout_warning": "warning",
    "timeout_error": "error",
}
TIMEOUT_RANGE = (1.0, 60.0)


@dataclass(frozen=True)
class NotifyConfig:
    """`[notifications]` de theme.toml: qué avisos emergentes salen (el registro siempre guarda)."""

    mode: str = "normal"
    toast: bool = True
    timeouts: tuple[tuple[str, float], ...] = ()
    position: str = "bottom-right"

    def timeout_of(self, severity: str) -> float | None:
        """Segundos configurados para la severidad, o `None` (valen los de fábrica o del aviso)."""
        return dict(self.timeouts).get(severity)


COPY_CHOICES = ("csv", "tsv", "json", "ndjson", "markdown", "insert")


@dataclass(frozen=True)
class CopyPrefs:
    """`[copy]` de `theme.toml`: formato por defecto, encabezados y texto de NULL."""

    format: str = "csv"
    headers: bool = True
    null: str = ""


@dataclass(frozen=True)
class ThemeState:
    """Tema e iconos efectivos y, si el archivo falló, el error (entonces valen los de fábrica)."""

    theme: str = DEFAULT_THEME
    icons: str = "unicode"
    error: str | None = None
    ok: bool = True
    notifications: NotifyConfig = NotifyConfig()
    restore: bool = True
    restore_production_text: bool = False
    harmonize: bool = True
    editor_mode: str = "normal"
    copy: CopyPrefs = field(default_factory=CopyPrefs)
    restore_unknown: bool = False  # archivo inválido sin preferencia clara: no restaurar ni guardar


def _parse_copy(value: object, text: str, file: str) -> CopyPrefs:
    if not isinstance(value, dict):
        raise ConfigError(file, _line_of(text, "copy"), "copy", "debe ser una tabla")
    prefs: dict[str, Any] = {}
    for key, item in value.items():
        line = _section_line(text, "copy", key)
        if key == "format":
            if item not in COPY_CHOICES:
                choices = ", ".join(COPY_CHOICES)
                raise ConfigError(file, line, "copy.format", f"debe ser uno de: {choices}")
        elif key == "headers":
            if not isinstance(item, bool):
                raise ConfigError(file, line, "copy.headers", "debe ser true o false")
        elif key == "null":
            if not isinstance(item, str) or len(item) > 32:
                raise ConfigError(
                    file, line, "copy.null", "debe ser un texto de hasta 32 caracteres"
                )
        else:
            raise ConfigError(
                file, line, f"copy.{key}", "clave desconocida (format, headers, null)"
            )
        prefs[key] = item
    return CopyPrefs(**prefs)


def _parse_editor(value: object, text: str, file: str) -> str:
    if not isinstance(value, dict):
        raise ConfigError(file, _line_of(text, "editor"), "editor", "debe ser una tabla")
    mode = "normal"
    for key, item in value.items():
        line = _section_line(text, "editor", key)
        if key != "mode":
            raise ConfigError(file, line, f"editor.{key}", "clave desconocida (usa mode)")
        if item not in EDITOR_MODES:
            raise ConfigError(file, line, "editor.mode", "debe ser 'normal' o 'vim'")
        mode = str(item)
    return mode


def _section_line(text: str, section: str, key: str) -> int | None:
    """Línea de `key` dentro de `[section]` (otras tablas pueden repetir la clave)."""
    inside = False
    pattern = re.compile(rf"^\s*({re.escape(section)}\s*\.\s*)?{re.escape(key)}\s*=")
    for n, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("["):
            inside = line.split("#")[0].strip().strip("[] ") == section
        elif (found := pattern.match(line)) and (inside or found.group(1)):
            return n
    return _line_of(text, section)


def _parse_environments(value: object, text: str, file: str) -> bool:
    if not isinstance(value, dict):
        raise ConfigError(
            file, _line_of(text, "environments"), "environments", "debe ser una tabla"
        )
    harmonize = True
    for key, item in value.items():
        line = _line_of(text, key)
        if key != "harmonize":
            raise ConfigError(
                file, line, f"environments.{key}", "clave desconocida (usa harmonize)"
            )
        if not isinstance(item, bool):
            raise ConfigError(file, line, "environments.harmonize", "debe ser true o false")
        harmonize = item
    return harmonize


def _line_of(text: str, key: str) -> int | None:
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for n, line in enumerate(text.splitlines(), 1):
        if pattern.match(line):
            return n
    return None


def _parse_notifications(value: object, text: str, file: str) -> NotifyConfig:
    if not isinstance(value, dict):
        raise ConfigError(
            file, _line_of(text, "notifications"), "notifications", "debe ser una tabla"
        )
    mode, toast, position = "normal", True, "bottom-right"
    timeouts: dict[str, float] = {}
    for key, item in value.items():
        line = _line_of(text, key)
        if key == "mode":
            if item not in NOTIFY_MODES:
                raise ConfigError(
                    file, line, "notifications.mode", "debe ser 'quiet', 'normal' o 'verbose'"
                )
            mode = str(item)
        elif key == "toast":
            if not isinstance(item, bool):
                raise ConfigError(file, line, "notifications.toast", "debe ser true o false")
            toast = item
        elif key in NOTIFY_TIMEOUTS:
            lo, hi = TIMEOUT_RANGE
            if isinstance(item, bool) or not isinstance(item, (int, float)) or not lo <= item <= hi:
                raise ConfigError(
                    file, line, f"notifications.{key}", f"debe ser un número de {lo:g} a {hi:g} s"
                )
            timeouts[NOTIFY_TIMEOUTS[key]] = float(item)
        elif key == "position":
            if item not in NOTIFY_POSITIONS:
                raise ConfigError(
                    file,
                    line,
                    "notifications.position",
                    "debe ser " + ", ".join(repr(p) for p in NOTIFY_POSITIONS),
                )
            position = str(item)
        else:
            raise ConfigError(
                file,
                line,
                f"notifications.{key}",
                "clave desconocida (usa mode, toast, timeout_info, timeout_warning, "
                "timeout_error o position)",
            )
    return NotifyConfig(mode, toast, tuple(sorted(timeouts.items())), position)


def parse_theme_all(
    text: str, valid: Collection[str], file: str = THEME_FILE
) -> tuple[str, str, NotifyConfig, bool, bool]:
    """(tema, iconos, notificaciones, restore, restore_production_text) o `ConfigError`."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        found = re.search(r"line (\d+)", str(exc))
        raise ConfigError(file, int(found.group(1)) if found else None, "", str(exc)) from exc
    theme, icons, notify = DEFAULT_THEME, "unicode", NotifyConfig()
    flags = {"restore": True, "restore_production_text": False}
    for key, value in data.items():
        line = _line_of(text, key)
        if key == "theme":
            if not isinstance(value, str):
                raise ConfigError(file, line, "theme", "debe ser texto")
            if value not in valid:
                shown = ", ".join(ordered_themes(valid)[:5])
                raise ConfigError(file, line, "theme", f"tema desconocido {value!r} (ej.: {shown})")
            theme = value
        elif key == "icons":
            if value not in ICON_MODES:
                raise ConfigError(file, line, "icons", "debe ser 'unicode' o 'ascii'")
            icons = str(value)
        elif key == "notifications":
            notify = _parse_notifications(value, text, file)
        elif key == "environments":
            _parse_environments(value, text, file)
        elif key == "editor":
            _parse_editor(value, text, file)
        elif key == "copy":
            _parse_copy(value, text, file)
        elif key in flags:
            if not isinstance(value, bool):
                raise ConfigError(file, line, key, "debe ser true o false")
            flags[key] = value
        else:
            raise ConfigError(
                file,
                line,
                key,
                "clave desconocida (usa theme, icons, restore, restore_production_text, "
                "[notifications], [environments], [editor] o [copy])",
            )
    return theme, icons, notify, flags["restore"], flags["restore_production_text"]


def parse_theme_full(
    text: str, valid: Collection[str], file: str = THEME_FILE
) -> tuple[str, str, NotifyConfig]:
    """Devuelve (tema, iconos, notificaciones) o lanza `ConfigError` con archivo, línea y campo."""
    theme, icons, notify, _, _ = parse_theme_all(text, valid, file)
    return theme, icons, notify


def parse_theme(text: str, valid: Collection[str], file: str = THEME_FILE) -> tuple[str, str]:
    """Devuelve (tema, iconos) o lanza `ConfigError` con archivo, línea y campo."""
    theme, icons, _ = parse_theme_full(text, valid, file)
    return theme, icons


def _mentions_restore(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return any(
        ("restor" in key.lower() and key != "restore_production_text") or _mentions_restore(item)
        for key, item in value.items()
    )


def restore_preference(text: str | None) -> bool | None:
    """`restore` de un `theme.toml` inválido; `None` si no se puede saber qué quería el usuario."""
    if text is None:
        return None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None
    if "restore" in data:
        return data["restore"] if isinstance(data["restore"], bool) else None
    return None if _mentions_restore(data) else True


def read_theme_file(
    config_dir: Path, valid: Collection[str], env: Mapping[str, str] | None = None
) -> ThemeState:
    """Lee `theme.toml` (opcional) y `TDB_ICONS`; ante cualquier error, valores de fábrica."""
    env = os.environ if env is None else env
    path = Path(config_dir) / THEME_FILE
    theme, icons, error, notify = DEFAULT_THEME, "unicode", None, NotifyConfig()
    restore, restore_prod, harmonize = True, False, True
    editor_mode = "normal"
    copy = CopyPrefs()
    raw_text: str | None = None
    unknown = False
    try:
        raw_text = path.read_text(encoding="utf-8")
        theme, icons, notify, restore, restore_prod = parse_theme_all(raw_text, valid)
        harmonize = _parse_environments(
            tomllib.loads(raw_text).get("environments", {}), raw_text, THEME_FILE
        )
        editor_mode = _parse_editor(tomllib.loads(raw_text).get("editor", {}), raw_text, THEME_FILE)
        copy = _parse_copy(tomllib.loads(raw_text).get("copy", {}), raw_text, THEME_FILE)
    except FileNotFoundError:
        pass
    except ConfigError as exc:
        error = str(exc)
    except (OSError, UnicodeDecodeError) as exc:
        error = f"{THEME_FILE}: no se pudo leer ({type(exc).__name__}: {exc})"
    if error:
        theme, icons, notify = DEFAULT_THEME, "unicode", NotifyConfig()
        wanted = restore_preference(raw_text)
        unknown = wanted is None
        restore, restore_prod, harmonize = bool(wanted), False, True
        editor_mode = "normal"
        copy = CopyPrefs()
    forced = env.get(ICONS_ENV, "").strip().lower()
    if forced in ICON_MODES:
        icons = forced
    elif forced:
        error = error or f"{ICONS_ENV}={forced!r} no es válido (usa unicode o ascii)"
    return ThemeState(
        theme,
        icons,
        error,
        error is None,
        notify,
        restore,
        restore_prod,
        harmonize,
        editor_mode,
        copy,
        unknown,
    )


def _rewrite_theme(
    config_dir: Path,
    valid: Collection[str],
    edit: Callable[[str], str],
    what: str,
) -> str | None:
    """Reescribe `theme.toml` con `edit` solo si no existe o es válido; atómico y con 0600."""
    path = Path(config_dir) / THEME_FILE
    tmp = path.with_name(f".{THEME_FILE}.tmp")
    try:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        if text:
            parse_theme(text, valid)
        out = edit(text)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(out)
        tmp.replace(path)
    except ConfigError as exc:
        return f"{exc}; {what} vale solo esta sesión"
    except (OSError, UnicodeDecodeError) as exc:
        with contextlib.suppress(OSError):
            tmp.unlink()
        return f"no se pudo escribir {THEME_FILE}: {exc}; {what} vale solo esta sesión"
    return None


def persist_theme(config_dir: Path, name: str, valid: Collection[str]) -> str | None:
    """Guarda `theme = name` en `theme.toml` sin tocar el resto; devuelve el error o `None`."""

    def edit(text: str) -> str:
        new_line = f'theme = "{name}"'
        pattern = re.compile(r"^(\s*)theme\s*=.*$", re.MULTILINE)
        if pattern.search(text):
            return pattern.sub(lambda m: f"{m.group(1)}{new_line}", text, count=1)
        return f"{new_line}\n{text}"

    return _rewrite_theme(config_dir, valid, edit, "el tema")


def _set_key(text: str, section_name: str, key: str, literal: str, expected: object) -> str:
    """Cambia solo `[sección] clave`; si el resultado no es exactamente eso, `ConfigError`."""
    lines = text.splitlines(keepends=True)
    value = re.compile(
        rf"""^(\s*(?:{section_name}\s*\.\s*)?{key}\s*=\s*)("(?:\\.|[^"\\])*"|'[^']*'|true|false)"""
    )
    header, section = None, ""
    for i, line in enumerate(lines):
        if line.lstrip().startswith("["):
            section = line.split("#")[0].strip().strip("[] ")
            if section == section_name:
                header = i
            continue
        found = value.match(line)
        dotted = found is not None and section_name in found.group(1)
        if found and ((section == section_name and not dotted) or (not section and dotted)):
            lines[i] = f"{found.group(1)}{literal}{line[found.end() :]}"
            break
    else:
        if header is not None:
            if not lines[header].endswith("\n"):
                lines[header] += "\n"
            lines.insert(header + 1, f"{key} = {literal}\n")
        else:
            gap = "" if not text else ("\n" if text.endswith("\n") else "\n\n")
            lines.append(f"{gap}[{section_name}]\n{key} = {literal}\n")
    out = "".join(lines)
    refused = ConfigError(THEME_FILE, None, section_name, "no se puede reescribir esa forma")
    try:
        before, after = tomllib.loads(text), tomllib.loads(out)
    except tomllib.TOMLDecodeError as exc:
        raise refused from exc
    table = {**before.get(section_name, {}), key: expected}
    if after != {**before, section_name: table}:
        raise refused
    return out


def _set_editor_mode(text: str, mode: str) -> str:
    return _set_key(text, "editor", "mode", f'"{mode}"', mode)


def persist_copy_pref(
    config_dir: Path, key: str, value: str | bool, valid: Collection[str]
) -> str | None:
    """Guarda `[copy] format` o `headers` sin tocar el resto; devuelve el error o `None`."""
    literal = ("true" if value else "false") if isinstance(value, bool) else f'"{value}"'
    return _rewrite_theme(
        config_dir,
        valid,
        lambda text: _set_key(text, "copy", key, literal, value),
        "el formato de copia",
    )


def persist_editor_mode(config_dir: Path, mode: str, valid: Collection[str]) -> str | None:
    """Guarda `[editor] mode` en `theme.toml` sin tocar el resto; devuelve el error o `None`."""
    return _rewrite_theme(config_dir, valid, lambda text: _set_editor_mode(text, mode), "el modo")


def ordered_themes(names: Iterable[str]) -> list[str]:
    """Catppuccin primero (en su orden) y el resto alfabético."""
    present = set(names)
    first = [n for n in CATPPUCCIN if n in present]
    return first + sorted(present - set(first))
