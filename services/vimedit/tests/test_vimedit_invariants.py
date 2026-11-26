# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Invariantes: nunca lanza, el cursor queda dentro del texto y deshacer restaura el original.
# ruff: noqa: S311
import random

from tdb_vimedit import Mode, VimEngine

POOL = [*"hjklwWbBeE0^$GfFtT;,%{}ndcyxXrRsSCDYpPuJ~<>iaIAoOvVq@\"/?:*#.123 abcz()[]'="] + [
    "escape",
    "enter",
    "backspace",
    "tab",
    "ctrl+r",
    "ctrl+v",
    "ctrl+w",
    "ctrl+u",
    "left",
    "right",
    "up",
    "down",
    "home",
    "end",
    "ctrl+x",
    "f1",
    "space",
]
ALPHABET = "ab c(){}[]\"' .,;éñ日"


def _text(rng: random.Random) -> str:
    rows = rng.randint(1, 6)
    return "\n".join(
        "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 12))) for _ in range(rows)
    )


def test_entrada_aleatoria_nunca_lanza_y_el_cursor_queda_dentro():
    rng = random.Random(20260401)
    for _ in range(400):
        eng = VimEngine(_text(rng), (rng.randint(0, 8), rng.randint(0, 15)))
        for _ in range(rng.randint(1, 40)):
            eng.feed(rng.choice(POOL))
            row, col = eng.cursor
            lines = eng.text.split("\n")
            assert 0 <= row < len(lines)
            assert 0 <= col <= len(lines[row])
            if eng.mode == Mode.NORMAL:
                assert col <= max(0, len(lines[row]) - 1)
        assert eng.internal_errors == []


def test_deshacer_todo_restaura_el_texto_original():
    rng = random.Random(7)
    changes = ["x", "dd", "dw", "ihola<Esc>", "ofoo<Esc>", "J", "~", ">>", "p", "cwzz<Esc>", "D"]
    from tdb_vimedit.notation import parse_keys

    for _ in range(150):
        text = _text(rng)
        eng = VimEngine(text, (0, 0))
        eng.feed("yy")
        for _ in range(rng.randint(1, 8)):
            for key in parse_keys(rng.choice(changes + ["j", "w", "$"])):
                eng.feed(key)
        for _ in range(60):
            eng.feed("u")
        assert eng.text == text


def test_rehacer_vuelve_al_estado_final():
    from tdb_vimedit.notation import parse_keys

    eng = VimEngine("uno dos\ntres", (0, 0))
    for key in parse_keys("dwjxA!<Esc>"):
        eng.feed(key)
    final = eng.text
    for _ in range(10):
        eng.feed("u")
    for _ in range(10):
        eng.feed("ctrl+r")
    assert eng.text == final


def test_patron_malicioso_no_cuelga_y_patron_invalido_es_literal():
    from tdb_vimedit.notation import parse_keys

    eng = VimEngine("a" * 5000 + "\nfoo[bar", (0, 0))
    for key in parse_keys("/a*a*a*a*a*a*a*a*b<CR>"):
        eng.feed(key)
    assert "E486" in eng.message
    for key in parse_keys("/[bar<CR>"):
        eng.feed(key)
    assert eng.cursor == (1, 3)
