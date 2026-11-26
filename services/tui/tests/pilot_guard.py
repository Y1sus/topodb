# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evita que Pilot espere para siempre a un animador que Textual ya detuvo al salir la app.
"""Al salir, la app detiene su animador antes de cerrar los widgets. Si uno anima en ese hueco,
`Pilot.press` aguarda un evento que nadie volverá a activar (visto con Textual 8.2.8)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from textual._animator import Animator

GUARDED = ("wait_until_complete", "wait_for_idle")


def _only_while_running(
    original: Callable[[Animator], Awaitable[None]],
) -> Callable[[Animator], Awaitable[None]]:
    async def wait(self: Animator) -> None:
        if self.app._running:
            await original(self)

    wait.tdb_original = original  # type: ignore[attr-defined]
    return wait


def install() -> None:
    for name in GUARDED:
        current = getattr(Animator, name)
        if not hasattr(current, "tdb_original"):
            setattr(Animator, name, _only_while_running(current))
