# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Fixture de backend en memoria para las pruebas de secrets.
import pytest
from secrets_fakes import MemoryKeyring


@pytest.fixture
def backend() -> MemoryKeyring:
    return MemoryKeyring()
