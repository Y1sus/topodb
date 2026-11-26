# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Regresión: una tecla durante la salida de la app no deja a Pilot esperando para siempre.
import asyncio

import pilot_guard
from textual.app import App, ComposeResult
from textual.widgets import Static

LIMIT = 2.0


class Quitting(App):
    def compose(self) -> ComposeResult:
        yield Static("x")


async def press_while_leaving() -> None:
    app = Quitting()
    async with app.run_test() as pilot:
        widget = app.query_one(Static)
        app.exit()
        async with asyncio.timeout(LIMIT):
            while app._running or app.animator._timer._task is not None:
                await asyncio.sleep(0.005)
        widget.styles.animate("opacity", 0.0, duration=0.2)
        await asyncio.wait_for(pilot.press("a"), LIMIT)
        await asyncio.wait_for(pilot.wait_for_animation(), LIMIT)


def test_press_returns_when_a_widget_animates_after_the_app_stopped():
    pilot_guard.install()
    asyncio.run(press_while_leaving())


def test_guard_still_waits_for_animations_of_a_running_app():
    pilot_guard.install()

    async def go() -> tuple[float, float]:
        app = Quitting()
        async with app.run_test() as pilot:
            widget = app.query_one(Static)
            widget.styles.animate("opacity", 0.0, duration=0.15)
            await asyncio.wait_for(app.animator.wait_until_complete(), LIMIT)
            await pilot.pause()
            return widget.styles.opacity, 0.0

    got, expected = asyncio.run(go())
    assert got == expected
