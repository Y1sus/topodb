# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Etiqueta de pestaña: icono de tipo, título, modificada y cierre, con el color del ambiente.
"""Compartida por las pestañas de editor (`Tabs` de Textual) y las del panel de datos.

El texto sin estilo del título no se toca: solo se añaden marcas alrededor. Los colores de la
insignia ya cumplen 4.5:1 (`env_badge`) y el resto sale del estilo atenuado del tema.
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.text import Text

ENGINE_TAG = {"mysql": "my", "mariadb": "ma", "postgresql": "pg", "mongodb": "mongo"}
ENV_MAX = 8
MODIFIED = "●"


@dataclass(frozen=True)
class TabInfo:
    """Lo que se pinta de una pestaña; `badge` es (fondo, texto) o `None` sin conexión."""

    title: str
    icon: str = ""
    engine: str = ""
    env: str = ""
    badge: tuple[str, str] | None = None
    modified: bool = False
    spin: str = ""
    flash: bool = False  # destello al terminar una tarea de una pestaña que no se estaba viendo


def engine_tag(engine: object) -> str:
    return ENGINE_TAG.get(str(getattr(engine, "value", engine) or "").lower(), "")


def env_tag(env: str) -> str:
    env = env.upper()
    return env if len(env) <= ENV_MAX else env[: ENV_MAX - 1] + "…"


def tab_label(info: TabInfo, close: str, quiet: str, *, lead: str = "", trail: str = "") -> Text:
    """`[lead]icono título ● ×[trail]`, toda del color del ambiente (sin insignia ni motor).

    El ambiente ya sale arriba, junto a la conexión; aquí solo se colorea. El cierre ocupa siempre
    el final (zona de clic).
    """
    text = Text(no_wrap=True, overflow="crop")
    text.append(lead)
    if info.icon:
        text.append(f"{info.icon} ", style=quiet)
    text.append(info.title)
    if info.spin:
        text.append(f" {info.spin}")
    if info.modified:
        text.append(f" {MODIFIED}", style="bold")
    text.append(f" {close}", style="bold")
    text.append(trail)
    if info.badge is not None:
        bg, fg = info.badge
        text.stylize(f"{fg} on {bg}")
    if info.flash:
        text.stylize("bold reverse")  # invierte los colores: mismo ancho y mismo contraste
    return text
