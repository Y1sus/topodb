# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Teclas de tmux en formato xterm: ctrl+enter y shift+enter llegan con su nombre correcto.
import pytest
from tdb_tui import terminal_keys
from textual._xterm_parser import XTermParser


@pytest.fixture(autouse=True)
def parche():
    terminal_keys.install()


def key_of(sequence: str) -> str:
    events = XTermParser()._parse_extended_key(sequence)
    assert events is not None and len(events) == 1
    return events[0].key


@pytest.mark.parametrize(
    ("sequence", "esperada"),
    [
        ("\x1b[27;5;13~", "ctrl+enter"),
        ("\x1b[27;2;13~", "shift+enter"),
        ("\x1b[27;6;13~", "ctrl+shift+enter"),
        ("\x1b[13;5u", "ctrl+enter"),
        ("\x1b[13;2u", "shift+enter"),
    ],
)
def test_ctrl_enter_y_shift_enter_en_ambos_formatos(sequence, esperada):
    assert key_of(sequence) == esperada


@pytest.mark.parametrize(
    ("sequence", "esperada"),
    [
        ("\x1b[27;3;82~", "alt+shift+r"),  # tmux en formato xterm: alt+R
        ("\x1b[27;4;82~", "alt+shift+r"),
        ("\x1b[82;3u", "alt+shift+r"),
        ("\x1b[27;3;114~", "alt+r"),
    ],
)
def test_alt_con_letra_mayuscula_se_lee_como_alt_shift(sequence, esperada):
    assert key_of(sequence) == esperada


def test_sin_alt_la_secuencia_con_mayuscula_no_se_toca():
    assert terminal_keys.translate("\x1b[27;6;82~") == "\x1b[82;6u"
    assert terminal_keys.translate("\x1b[82;5u") == "\x1b[82;5u"


def test_translate_solo_toca_el_formato_modify_other_keys():
    assert terminal_keys.translate("\x1b[27;5;13~") == "\x1b[13;5u"
    assert terminal_keys.translate("\x1b[13;5u") == "\x1b[13;5u"
    assert terminal_keys.translate("\x1b[3~") == "\x1b[3~"
    assert terminal_keys.translate("hola") == "hola"


def test_el_parche_es_idempotente():
    terminal_keys.install()
    terminal_keys.install()
    assert key_of("\x1b[27;5;13~") == "ctrl+enter"


def test_el_sondeo_describe_las_secuencias_de_ctrl_enter():
    from tdb_tui import probe

    assert "NO distingue" in probe.describe(b"\r")
    assert "modifyOtherKeys" in probe.describe(b"\x1b[27;5;13~")
    assert "csi-u" in probe.describe(b"\x1b[13;5u")
    assert probe.describe(b"x") == ""
