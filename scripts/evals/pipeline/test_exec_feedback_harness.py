# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta (sin red) de las ayudas puras del eval de marcas y actividad.
import sys
from pathlib import Path

E2E = Path(__file__).resolve().parents[1] / "e2e"
sys.path.insert(0, str(E2E))
import exec_feedback_helpers as h  # noqa: E402


def test_margin_glyph_both_layouts():
    assert h.margin_glyph(" ✓  1 SELECT", 6, before_number=True) == "✓"
    assert h.margin_glyph(" 12✓ x", 5) == "✓"
    assert h.margin_glyph("", 5) == ""


def test_split_tail_variants():
    g = 4
    t = h.split_tail("abc SELECT 1   415 ms", g)
    assert (t.body, t.time, t.detail) == ("SELECT 1", "415 ms", "")
    t = h.split_tail("abc SELECT 1   2 s · QueryError: x · y", g)
    assert (t.time, t.detail) == ("2 s", "QueryError: x · y")
    t = h.split_tail("abc DELETE FROM t   esperando confirmación · regla", g)
    assert t.time == h.WAIT_TEXT and t.detail == "regla"
    t = h.split_tail("abc DROP TABLE t   regla del guard", g)
    assert t.time is None and t.detail == "regla del guard"
    assert h.split_tail("abc SELECT 1", g).time is None


def test_seconds_and_bar_parsers():
    assert h.seconds_of("415 ms") == 0.415
    assert h.seconds_of("5 s") == 5.0
    assert h.seconds_of("1:07") == 67.0
    assert h.seconds_of("nada") is None
    bar = "⠋ mysql local/db · SELECT 1 · 0:07 · esc para cancelar | x"
    assert h.bar_clock(bar) == 7 and h.bar_glyph(bar) == "⠋"
    assert h.bar_clock("mysql local | último: 0.003 s") is None
    badged = f"☰ 12 | {bar}"
    assert h.strip_badge(badged) == bar and h.strip_badge(bar) == bar
    assert h.bar_glyph(h.strip_badge(" N 3 | ⠙ x")) == "⠙"
    assert h.target_lines("a | Ejecutará: líneas 4-6 | b") == (4, 6)
    assert h.target_lines("Ejecutará: línea 7") == (7, 7)
    assert h.target_lines("sin nada") is None
    assert h.span_rows({2, 3, 5}) == (3, 6) and h.span_rows(set()) is None


def test_highlight_tables_are_consistent():
    for script, positions in ((h.HL_SQL, h.HL_POSITIONS), (h.HL_MONGO, h.HL_POSITIONS_MONGO)):
        lines = script.split("\n")
        assert len(lines) == 10
        assert len(positions) >= 12
        for (row, col), allowed in positions:
            assert 0 <= row < len(lines) and 0 <= col <= len(lines[row])
            assert allowed <= set(h.HL_CORE)
        literals = {lit for _, a in positions for lit in a}
        assert literals == set(h.HL_CORE)
        for lit, (lo, hi) in h.HL_CORE.items():
            assert str(lit) in "\n".join(lines[lo : hi + 1])


def test_sabotage_registry_has_at_least_five_unique_names():
    assert len(h.SABOTAGES) >= 5 and len(set(h.SABOTAGES)) == len(h.SABOTAGES)
    src = (E2E / "test_tui_exec_feedback_eval.py").read_text(encoding="utf-8")
    for name in h.SABOTAGES:
        assert f'"{name}"' in src


def test_smoke_includes_the_short_exec_feedback_case():
    run = (E2E.parent / "run_evals.sh").read_text(encoding="utf-8")
    assert "test_tui_exec_feedback_error_mark" in run
