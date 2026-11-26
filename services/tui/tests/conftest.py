# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Config de pytest de la tui: permite sockets unix (self-pipe de asyncio) y mantiene TCP bloqueado.
from pathlib import Path

import home_guard
import pilot_guard
import pytest
from pytest_socket import disable_socket, enable_socket

pilot_guard.install()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    enable_socket()
    disable_socket(allow_unix_socket=True)


@pytest.fixture(scope="session", autouse=True)
def _pilot_idle_fino():
    """Textual espera ventanas de 20 ms para detectar reposo; con 2 ms las pruebas bajan ~5x."""
    import textual._wait as wait

    previo = (wait.SLEEP_GRANULARITY, wait.SLEEP_IDLE)
    wait.SLEEP_GRANULARITY = 0.002
    wait.SLEEP_IDLE = wait.SLEEP_GRANULARITY / 20.0
    yield
    wait.SLEEP_GRANULARITY, wait.SLEEP_IDLE = previo


@pytest.fixture(scope="session", autouse=True)
def real_home_baseline():
    """Instantánea del HOME real al empezar; al terminar la sesión, cualquier cambio es un error."""
    real = Path.home()
    before = home_guard.snapshot(real)
    yield real, before
    changes = home_guard.diff(before, home_guard.snapshot(real))
    if changes:
        pytest.fail(
            "las pruebas de la tui tocaron el HOME real: " + "; ".join(changes), pytrace=False
        )


@pytest.fixture(autouse=True)
def _home_aislado(tmp_path_factory, monkeypatch):
    """HOME y los XDG_* de cada prueba van a un directorio temporal: nada llega al HOME real."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    for var, sub in (
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_CACHE_HOME", ".cache"),
    ):
        monkeypatch.setenv(var, str(home / sub))
