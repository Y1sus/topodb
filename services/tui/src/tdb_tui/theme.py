# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tema de la tui: paleta Catppuccin, contraste WCAG, colores de ambiente, resaltado e iconos.
"""Única fuente de colores literales de la tui (`test_tui_theme` lo vigila).

Los CSS solo usan variables del tema (`$surface`, `$primary`, `$tdb-*`...). Aquí se calculan las
variables `tdb-*` de cada tema con `ensure_contrast`, de modo que todo texto cumpla WCAG 4.5:1
sobre los fondos donde se pinta, también en latte. `theme.toml` es opcional y cae a los valores
de fábrica ante cualquier error, igual que `keymap.toml`.
"""

from __future__ import annotations

import contextlib
import os
import re
import tomllib
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from rich.style import Style
from tdb_config import ConfigError
from textual._text_area_theme import TextAreaTheme
from textual.color import Color
from textual.theme import Theme

DEFAULT_THEME = "catppuccin-mocha"
CATPPUCCIN = ("catppuccin-mocha", "catppuccin-macchiato", "catppuccin-frappe", "catppuccin-latte")
THEME_FILE = "theme.toml"
ICON_MODES = ("unicode", "ascii")
ICONS_ENV = "TDB_ICONS"
MIN_CONTRAST = 4.5

NEUTRAL = "#888888"
PROD_FALLBACK = "#cc2222"
FALLBACK_BG = "#1e1e2e"
FALLBACK_FG = "#cdd6f4"

# Paletas oficiales Catppuccin (solo los tonos que usa la tui).
FLAVORS: dict[str, dict[str, str]] = {
    "catppuccin-mocha": {
        "rosewater": "#f5e0dc", "mauve": "#cba6f7", "green": "#a6e3a1", "peach": "#fab387",
        "sky": "#89dceb", "blue": "#89b4fa", "yellow": "#f9e2af", "maroon": "#eba0ac",
        "lavender": "#b4befe", "overlay": "#9399b2",
    },
    "catppuccin-macchiato": {
        "rosewater": "#f4dbd6", "mauve": "#c6a0f6", "green": "#a6da95", "peach": "#f5a97f",
        "sky": "#91d7e3", "blue": "#8aadf4", "yellow": "#eed49f", "maroon": "#ee99a0",
        "lavender": "#b7bdf8", "overlay": "#939ab7",
    },
    "catppuccin-frappe": {
        "rosewater": "#f2d5cf", "mauve": "#ca9ee6", "green": "#a6d189", "peach": "#ef9f76",
        "sky": "#99d1db", "blue": "#8caaee", "yellow": "#e5c890", "maroon": "#ea999c",
        "lavender": "#babbf1", "overlay": "#949cbb",
    },
    "catppuccin-latte": {
        "rosewater": "#dc8a78", "mauve": "#8839ef", "green": "#40a02b", "peach": "#fe640b",
        "sky": "#04a5e5", "blue": "#1e66f5", "yellow": "#df8e1d", "maroon": "#e64553",
        "lavender": "#7287fd", "overlay": "#7c7f93",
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


def env_base(raw: str | None, role: str | None, pal: Palette) -> Color:
    """Color base: el propio del ambiente, o el del rol en el tema, o el neutro."""
    if has_own_color(raw):
        return Color.parse(raw or NEUTRAL)
    return pal.role(role) if role else mix(pal.text, pal.surface, 0.4)


def env_text(raw: str | None, role: str | None, pal: Palette) -> str:
    """Color de texto del ambiente legible sobre fondo, superficie y panel."""
    return ensure_contrast(env_base(raw, role, pal), pal.backgrounds).hex6


def env_badge(raw: str | None, role: str | None, pal: Palette) -> tuple[str, str]:
    """(fondo, texto) de una insignia del ambiente; el par cumple 4.5:1."""
    bg = env_base(raw, role, pal)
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
    "mark-ok": ("✓", "v"),
    "mark-err": ("✗", "x"),
    "mark-warn": ("⚠", "!"),
    "mark-cancel": ("⊘", "-"),
    "mark-block": ("🛡", "#"),
    "mark-queue": ("●", "."),
}

SPINNER_FRAMES = {"unicode": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏", "ascii": "|/-\\"}


def spinner_frame(tick: int, mode: str = "unicode") -> str:
    frames = SPINNER_FRAMES.get(mode, SPINNER_FRAMES["unicode"])
    return frames[tick % len(frames)]


def icon(name: str, mode: str = "unicode") -> str:
    pair = ICONS.get(name, ("", ""))
    return pair[1] if mode == "ascii" else pair[0]


# --------------------------------------------------------------------------- theme.toml


@dataclass(frozen=True)
class ThemeState:
    """Tema e iconos efectivos y, si el archivo falló, el error (entonces valen los de fábrica)."""

    theme: str = DEFAULT_THEME
    icons: str = "unicode"
    error: str | None = None
    ok: bool = True


def _line_of(text: str, key: str) -> int | None:
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for n, line in enumerate(text.splitlines(), 1):
        if pattern.match(line):
            return n
    return None


def parse_theme(text: str, valid: Collection[str], file: str = THEME_FILE) -> tuple[str, str]:
    """Devuelve (tema, iconos) o lanza `ConfigError` con archivo, línea y campo."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        found = re.search(r"line (\d+)", str(exc))
        raise ConfigError(file, int(found.group(1)) if found else None, "", str(exc)) from exc
    theme, icons = DEFAULT_THEME, "unicode"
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
        else:
            raise ConfigError(file, line, key, "clave desconocida (usa theme o icons)")
    return theme, icons


def read_theme_file(
    config_dir: Path, valid: Collection[str], env: Mapping[str, str] | None = None
) -> ThemeState:
    """Lee `theme.toml` (opcional) y `TDB_ICONS`; ante cualquier error, valores de fábrica."""
    env = os.environ if env is None else env
    path = Path(config_dir) / THEME_FILE
    theme, icons, error = DEFAULT_THEME, "unicode", None
    try:
        theme, icons = parse_theme(path.read_text(encoding="utf-8"), valid)
    except FileNotFoundError:
        pass
    except ConfigError as exc:
        error = str(exc)
    except (OSError, UnicodeDecodeError) as exc:
        error = f"{THEME_FILE}: no se pudo leer ({type(exc).__name__}: {exc})"
    if error:
        theme, icons = DEFAULT_THEME, "unicode"
    forced = env.get(ICONS_ENV, "").strip().lower()
    if forced in ICON_MODES:
        icons = forced
    elif forced:
        error = error or f"{ICONS_ENV}={forced!r} no es válido (usa unicode o ascii)"
    return ThemeState(theme, icons, error, error is None)


def persist_theme(config_dir: Path, name: str, valid: Collection[str]) -> str | None:
    """Guarda `theme = name` en `theme.toml` sin tocar el resto; devuelve el error o `None`.

    Solo escribe si el archivo no existe o es válido: reemplaza únicamente la línea `theme` (o la
    agrega al inicio) y escribe de forma atómica con permisos 0600.
    """
    path = Path(config_dir) / THEME_FILE
    tmp = path.with_name(f".{THEME_FILE}.tmp")
    try:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        if text:
            parse_theme(text, valid)
        new_line = f'theme = "{name}"'
        pattern = re.compile(r"^(\s*)theme\s*=.*$", re.MULTILINE)
        if pattern.search(text):
            out = pattern.sub(lambda m: f"{m.group(1)}{new_line}", text, count=1)
        else:
            out = f"{new_line}\n{text}"
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(out)
        tmp.replace(path)
    except ConfigError as exc:
        return f"{exc}; el tema vale solo esta sesión"
    except (OSError, UnicodeDecodeError) as exc:
        with contextlib.suppress(OSError):
            tmp.unlink()
        return f"no se pudo escribir {THEME_FILE}: {exc}; el tema vale solo esta sesión"
    return None


def ordered_themes(names: Iterable[str]) -> list[str]:
    """Catppuccin primero (en su orden) y el resto alfabético."""
    present = set(names)
    first = [n for n in CATPPUCCIN if n in present]
    return first + sorted(present - set(first))
