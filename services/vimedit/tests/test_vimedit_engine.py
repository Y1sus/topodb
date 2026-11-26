# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Comportamiento observable: eventos, modos, propiedades, línea de comandos y no soportados.
from tdb_vimedit import (
    Beep,
    CursorMoved,
    ExecuteRequested,
    Mode,
    ModeChanged,
    QuitRequested,
    SaveRequested,
    TextChanged,
    VimEngine,
)
from tdb_vimedit.notation import format_keys, parse_keys


def feed(eng: VimEngine, keys: str) -> list:
    out: list = []
    for k in parse_keys(keys):
        out.extend(eng.feed(k))
    return out


def test_eventos_de_texto_cursor_y_modo():
    eng = VimEngine("hola mundo", (0, 0))
    assert eng.feed("w") == [CursorMoved()]
    ev = eng.feed("i")
    assert ev == [ModeChanged(Mode.INSERT)]
    ev = eng.feed("x")
    assert TextChanged() in ev and CursorMoved() in ev
    ev = eng.feed("escape")
    assert ModeChanged(Mode.NORMAL) in ev
    assert eng.text == "hola xmundo"


def test_comandos_ex_emiten_eventos():
    eng = VimEngine("a\nb", (0, 0))
    assert SaveRequested() in feed(eng, ":w<CR>")
    ev = feed(eng, ":wq<CR>")
    assert SaveRequested() in ev and QuitRequested(False) in ev
    assert QuitRequested(False) in feed(eng, ":q<CR>")
    assert QuitRequested(True) in feed(eng, ":q!<CR>")
    ev = feed(eng, ":x<CR>")
    assert SaveRequested() in ev and QuitRequested(False) in ev
    assert ExecuteRequested() in feed(eng, ":run<CR>")


def test_ir_a_linea_y_sustituir():
    eng = VimEngine("uno\ndos\ntres dos", (0, 0))
    feed(eng, ":2<CR>")
    assert eng.cursor[0] == 1
    feed(eng, ":%s/dos/X/g<CR>")
    assert eng.text == "uno\nX\ntres X"
    feed(eng, ":s/zzz/y/<CR>")
    assert "E486" in eng.message


def test_propiedades_pending_cmdline_message_selection_registers():
    eng = VimEngine("uno dos", (0, 0))
    eng.feed("2")
    eng.feed("d")
    assert eng.pending == "2d"
    eng.feed("escape")
    assert eng.pending == ""
    eng.feed('"')
    eng.feed("a")
    assert eng.pending == '"a'
    feed(eng, "yw")
    assert eng.registers["a"] == "uno " and eng.registers['"'] == "uno "
    eng.feed(":")
    assert eng.mode == Mode.COMMAND
    feed(eng, "s/u/U")
    assert eng.cmdline == "s/u/U"
    eng.feed("escape")
    assert eng.mode == Mode.NORMAL and eng.cmdline == ""
    feed(eng, "vl")
    assert eng.mode == Mode.VISUAL and eng.selection == ((0, 0), (0, 1))
    eng.feed("V")
    assert eng.mode == Mode.VISUAL_LINE


def test_lo_no_soportado_da_beep_y_mensaje_sin_excepcion():
    eng = VimEngine("abc", (0, 0))
    for key in ["ctrl+v", "z", "ctrl+x", "f1"]:
        ev = eng.feed(key)
        assert ev == [Beep()] or key == "z"
    ev = feed(eng, "zz")
    assert Beep() in ev and eng.message
    for cmd in (":nada<CR>", ":set nu<CR>", ":sort<CR>"):
        ev = feed(eng, cmd)
        assert Beep() in ev and "E492" in eng.message
    assert eng.text == "abc"
    assert eng.internal_errors == []


def test_insertar_con_sangria_automatica_y_escape_retrocede():
    eng = VimEngine("    uno", (0, 0))
    feed(eng, "A<CR>dos<Esc>")
    assert eng.text == "    uno\n    dos"
    assert eng.cursor == (1, 6)
    feed(eng, "o<Esc>")
    assert eng.text.endswith("dos\n")


def test_contador_de_insercion_y_punto():
    eng = VimEngine("x", (0, 0))
    feed(eng, "3ia<Esc>")
    assert eng.text == "aaax"
    feed(eng, "$.")
    assert eng.text == "aaaaaax"


def test_macros_y_registro_arroba_arroba():
    eng = VimEngine("a b c d e f", (0, 0))
    feed(eng, "qadwq")
    assert eng.recording is None and eng.registers["a"] == "dw"
    feed(eng, "@a@@")
    assert eng.text == "d e f"
    feed(eng, "u")
    assert eng.text == "c d e f"


def test_una_macro_que_falla_se_aborta():
    eng = VimEngine("abc\nabc\nabc", (0, 0))
    feed(eng, "qaxjq")
    feed(eng, "5@a")
    assert eng.text == "bc\nbc\nbc"


def test_visual_operadores_y_sustitucion_de_rango():
    eng = VimEngine("uno dos\ntres cuatro", (0, 0))
    feed(eng, "vey")
    assert eng.registers["0"] == "uno"
    feed(eng, "Vjd")
    assert eng.text == ""
    eng = VimEngine("a b\nc d", (0, 0))
    feed(eng, "Vj:s/ /_/<CR>")
    assert eng.text == "a_b\nc_d"


def test_buscar_n_y_asterisco():
    eng = VimEngine("foo bar\nbaz foo", (0, 0))
    feed(eng, "/foo<CR>")
    assert eng.cursor == (1, 4)
    feed(eng, "n")
    assert eng.cursor == (0, 0)
    feed(eng, "*")
    assert eng.cursor == (1, 4)
    feed(eng, "#")
    assert eng.cursor == (0, 0)


def test_objetos_de_texto_y_comillas():
    eng = VimEngine('f(a, "b c") x', (0, 3))
    feed(eng, 'ci"Z<Esc>')
    assert eng.text == 'f(a, "Z") x'
    feed(eng, "di(")
    assert eng.text == "f() x"


def test_notacion_de_teclas_ida_y_vuelta():
    keys = parse_keys("2dw<Esc><C-r><lt>x<CR>")
    assert keys == ["2", "d", "w", "escape", "ctrl+r", "<", "x", "enter"]
    assert format_keys(keys) == "2dw<Esc><C-r><lt>x<CR>"


def test_unicode_y_texto_vacio_no_rompen():
    eng = VimEngine("", (5, 5))
    assert eng.cursor == (0, 0)
    feed(eng, "iñandú日本<Esc>")
    feed(eng, "ddu")
    assert eng.text == "ñandú日本"
    eng = VimEngine("ñandú 日本", (0, 0))
    feed(eng, "wD")
    assert eng.text == "ñandú "
