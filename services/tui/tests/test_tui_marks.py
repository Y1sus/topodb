# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Núcleo puro de marcas, actividad y avisos: tiempos, ajuste por edición, estados y contraste.
import random
from types import SimpleNamespace

import pytest
from rich.cells import cell_len
from tdb_contracts import Action, Statement, StatementKind, StatementReport
from tdb_tui import theme as T
from tdb_tui import toasts
from tdb_tui.activity import Activity, abbreviate, activity_text, export_speed, primary
from tdb_tui.marks import (
    IN_FLIGHT,
    LOOK,
    MarkBoard,
    MarkState,
    RunMarks,
    attention_of,
    edit_span,
    fingerprint,
    fmt_clock,
    fmt_elapsed,
    target_of,
    translate,
)
from textual.theme import BUILTIN_THEMES
from tui_helpers import gate_sample


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0 ms"),
        (0.415, "415 ms"),
        (0.9994, "999 ms"),
        (1, "1 s"),
        (3.9, "3 s"),
        (59.99, "59 s"),
        (60, "1:00"),
        (67, "1:07"),
        (3600, "60:00"),
        (-5, "0 ms"),
    ],
)
def test_formato_de_tiempo_de_la_linea(seconds, text):
    assert fmt_elapsed(seconds) == text


def test_reloj_de_la_barra():
    assert [fmt_clock(s) for s in (0, 7.9, 59, 61, 600)] == [
        "0:00",
        "0:07",
        "0:59",
        "1:01",
        "10:00",
    ]


def stmt(text, start, kind=StatementKind.SELECT):
    return Statement(text, kind, start, start + len(text))


def report(st, error=None, rows=1, elapsed=0.415):
    return StatementReport(st, elapsed, rows, error)


# ------------------------------------------------------------------ ajuste por edición


def test_edit_span_inserta_borra_y_reemplaza():
    assert edit_span("abc", "abXc") == edit_span("abc", "abXc")
    sp = edit_span("select 1;", "select 12;")
    assert (sp.start, sp.old_end, sp.new_end) == (8, 8, 9)
    sp = edit_span("select 12;", "select 1;")
    assert (sp.start, sp.old_end, sp.new_end, sp.delta) == (8, 9, 8, -1)
    same = edit_span("x", "x")
    assert same.delta == 0


def test_translate_antes_despues_y_solapado():
    sp = edit_span("aaa;bbb;ccc;", "aaa;bXbb;ccc;")
    assert translate(0, 4, sp) == (0, 4)
    assert translate(4, 8, sp) is None
    assert translate(8, 12, sp) == (9, 13)


@pytest.mark.parametrize("seed", range(40))
def test_propiedad_una_marca_que_sobrevive_conserva_exactamente_su_texto(seed):
    rng = random.Random(seed)  # noqa: S311
    words = ["select 1;", "update t set a=1;", "delete from t;", "drop table x;", "x;"]
    for _ in range(30):
        parts = [rng.choice(words) for _ in range(rng.randint(1, 6))]
        text = "\n".join(parts)
        board = MarkBoard(text=text)
        pos = 0
        for p in parts:
            board.add(text, pos, pos + len(p), MarkState.OK)
            pos += len(p) + 1
        before = {m.fp: text[m.start : m.end] for m in board.marks}
        lo = rng.randint(0, len(text))
        hi = rng.randint(lo, min(len(text), lo + 6))
        new = text[:lo] + rng.choice(["", "z", "ab\n", "select"]) + text[hi:]
        board.sync(new)
        for m in board.marks:
            assert new[m.start : m.end] == before[m.fp]
            assert fingerprint(new, m.start, m.end) == m.fp
        assert all(m.alive for m in board.marks)


def test_editar_una_sentencia_borra_solo_su_marca_y_las_demas_se_desplazan():
    text = "select 1;\nselect 2;\nselect 3;"
    board = MarkBoard(text=text)
    for s in (0, 10, 20):
        board.add(text, s, s + 9, MarkState.OK)
    board.sync("select 0;\nselect 1;\nselect 2;\nselect 3;".replace("select 0;\n", "-- c\n", 1))
    assert len(board.marks) == 3
    new = board.text.replace("select 2;", "select 22;")
    board.sync(new)
    assert [new[m.start : m.end] for m in board.marks] == ["select 1;", "select 3;"]
    assert [m.row for m in board.marks] == [1, 3]


def test_escribir_justo_despues_del_punto_y_coma_no_borra_la_marca():
    board = MarkBoard(text="select 1;")
    board.add("select 1;", 0, 9, MarkState.OK)
    board.sync("select 1;\nsel")
    assert len(board.marks) == 1
    board.sync("select 1;\nselect 2;")
    assert len(board.marks) == 1


def test_sustituir_todo_el_texto_descarta_todas_las_marcas():
    board = MarkBoard(text="select 1;\nselect 2;")
    board.add(board.text, 0, 9, MarkState.OK)
    board.sync("otra cosa;")
    assert board.marks == []


def test_add_rechaza_una_sentencia_cuyo_texto_ya_cambio():
    board = MarkBoard(text="select 2;")
    assert board.add("select 1;", 0, 9, MarkState.QUEUED) is None
    assert board.marks == []


def test_add_traduce_cuando_la_edicion_fue_antes_de_la_sentencia():
    board = MarkBoard(text="-- c\nselect 1;")
    m = board.add("select 1;", 0, 9, MarkState.QUEUED)
    assert m is not None and (m.start, m.end) == (5, 14)


def test_una_marca_nueva_reemplaza_las_que_solapa():
    text = "select 1; select 2;"
    board = MarkBoard(text=text)
    a = board.add(text, 0, 9, MarkState.OK)
    b = board.add(text, 10, 19, MarkState.OK)
    c = board.add(text, 0, 19, MarkState.ERROR)
    assert board.marks == [c] and not a.alive and not b.alive


def test_limpiar_solo_terminales_conserva_las_en_vuelo():
    text = "select 1;\nselect 2;"
    board = MarkBoard(text=text)
    board.add(text, 0, 9, MarkState.OK)
    run = board.add(text, 10, 19, MarkState.RUNNING)
    board.clear(terminal_only=True)
    assert board.marks == [run]
    board.clear()
    assert board.marks == []


# ------------------------------------------------------------------ estados de una ejecución

SCRIPT = "select 1;\nupdate t set a=1;\ndelete from t;"


def sts():
    return [
        stmt("select 1;", 0),
        stmt("update t set a=1;", 10, StatementKind.UPDATE),
        stmt("delete from t;", 28, StatementKind.DELETE),
    ]


def decision(action, reason=""):
    return SimpleNamespace(action=action, reason=reason)


def test_reejecutar_sustituye_las_marcas_anteriores_sin_duplicarlas():
    board = MarkBoard(text=SCRIPT)
    first = RunMarks(board, SCRIPT)
    first.show_plan(sts())
    old = list(board.marks)
    assert len(old) == 3
    again = RunMarks(board, SCRIPT)
    again.show_plan(sts())
    assert len(board.marks) == 3 and not any(m.alive for m in old)
    only = RunMarks(board, SCRIPT)
    only.show_plan(sts()[1:2])  # re-ejecutar una sola conserva las marcas de las demás
    starts = sorted(m.start for m in board.marks)
    assert starts == [s.start for s in sts()]
    assert [m.alive for m in again.marks] == [True, False, True]


def test_estados_por_sentencia_en_un_script_de_3():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts())
    assert [m.state for m in board.marks] == [MarkState.QUEUED] * 3
    rm.started(0, 100.0)
    assert [m.state for m in board.marks][0] is MarkState.RUNNING
    rm.finished(0, report(sts()[0]))
    rm.started(1, 101.0)
    rm.finished(1, report(sts()[1], rows=0))
    rm.started(2, 102.0)
    rm.finished(2, report(sts()[2], error="boom"))
    assert [m.state for m in board.marks] == [MarkState.OK, MarkState.WARN, MarkState.ERROR]
    assert board.marks[1].detail == "0 filas afectadas"
    assert board.marks[2].detail == "boom"
    assert all(m.elapsed == 0.415 for m in board.marks)


def test_cancelar_marca_cancelada_la_que_corre_y_las_que_faltan():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts())
    rm.started(0, 1.0)
    rm.finished(0, report(sts()[0]))
    rm.started(1, 2.0)
    rm.run_finished(cancelled=True)
    assert [m.state for m in board.marks] == [
        MarkState.OK,
        MarkState.CANCELLED,
        MarkState.CANCELLED,
    ]


def test_error_con_cancelacion_pedida_es_cancelada_no_error():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts()[:1])
    rm.started(0, 1.0)
    rm.finished(0, report(sts()[0], error="interrupted"), cancel_requested=True)
    assert board.marks[0].state is MarkState.CANCELLED


def test_fallo_sin_continuar_deja_sin_marca_lo_que_no_corrio():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts())
    rm.started(0, 1.0)
    rm.finished(0, report(sts()[0], error="x"))
    rm.run_finished(cancelled=False, message="fallo")
    assert [m.state for m in board.marks] == [MarkState.ERROR]


def test_confirmacion_pendiente_bloqueo_y_declinada():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    ds = [decision(Action.ALLOW), decision(Action.ALLOW), decision(Action.CONFIRM, "sin WHERE")]
    rm.show_plan(sts(), ds)
    assert [m.state for m in board.marks] == [
        MarkState.QUEUED,
        MarkState.QUEUED,
        MarkState.WAITING,
    ]
    assert "esperando confirmación" in board.marks[2].end_text(0)
    rm.declined()
    assert {m.state for m in board.marks} == {MarkState.CANCELLED}

    board2 = MarkBoard(text=SCRIPT)
    rm2 = RunMarks(board2, SCRIPT)
    ds2 = [decision(Action.ALLOW), decision(Action.BLOCK, "read_only"), decision(Action.ALLOW)]
    rm2.show_plan(sts(), ds2)
    rm2.blocked(["read_only"])
    assert [m.state for m in board2.marks] == [MarkState.BLOCKED]
    assert board2.marks[0].detail == "read_only"
    assert board2.marks[0].end_text(0) == "read_only"


def test_bloqueo_sin_decisiones_alineadas_marca_todas():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts(), [])
    rm.blocked(["regla x"])
    assert [m.state for m in board.marks] == [MarkState.BLOCKED] * 3


def test_confirmar_pasa_a_en_cola_y_dismiss_quita_las_de_la_corrida():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts(), [decision(Action.CONFIRM, "r")] * 3)
    rm.confirmed()
    assert {m.state for m in board.marks} == {MarkState.QUEUED}
    rm.dismiss()
    assert board.marks == []


def test_marca_editada_a_media_corrida_no_rompe_los_eventos_siguientes():
    board = MarkBoard(text=SCRIPT)
    rm = RunMarks(board, SCRIPT)
    rm.show_plan(sts())
    board.sync(SCRIPT.replace("select 1;", "select 11;"))
    rm.started(0, 1.0)
    rm.finished(0, report(sts()[0]))
    rm.started(1, 2.0)
    assert [m.state for m in board.marks] == [MarkState.RUNNING, MarkState.QUEUED]
    assert [m.row for m in board.marks] == [1, 2]


def test_gancho_de_advertencias_del_contrato_v7():
    st = stmt("insert into t values (1);", 0, StatementKind.INSERT)
    rep = report(st)
    assert attention_of(rep) is None
    fake = SimpleNamespace(statement=st, rows_affected=1, warnings=("Data truncated",))
    assert attention_of(fake) == "Data truncated"
    sel = report(stmt("select 1;", 0), rows=0)
    assert attention_of(sel) is None


def test_tiempo_en_vivo_y_final_en_el_texto_de_fin_de_linea():
    board = MarkBoard(text="select 1;")
    m = board.add("select 1;", 0, 9, MarkState.RUNNING, t0=10.0)
    assert m.end_text(13.2) == "3 s"
    m.state, m.elapsed = MarkState.OK, 0.415
    assert m.end_text(99) == "415 ms"
    assert m.describe(0).startswith("correcta")


def test_target_cubre_el_rango_y_las_filas_de_las_sentencias():
    text = "select 1;\nselect\n  2;\nselect 3;"
    sel = [stmt("select\n  2;", 10)]
    t = target_of(sel, text)
    assert (t.start, t.end, t.first, t.last) == (10, 21, 1, 2)
    assert t.label == "líneas 2-3"
    assert target_of([stmt("select 1;", 0)], text).label == "línea 1"
    assert target_of([], text) is None
    assert target_of([Statement("x", StatementKind.OTHER, 5, None)], "abcdefgh").end == 6


# ------------------------------------------------------------------ actividad


def test_barra_de_actividad_una_o_varias_tareas_y_estilo_tras_3_s():
    one = [Activity("run", "query", "Local/app · SELECT 1", 100.0, True, "1/2")]
    quick = activity_text(one, 102.0, "⠋", info="blue", warn="yellow", muted="grey")
    assert "⠋ Local/app · SELECT 1" in quick.plain
    assert "0:02" in quick.plain and "esc cancela" in quick.plain
    assert "en curso" not in quick.plain
    slow = activity_text(one, 103.5, "⠋", info="blue", warn="yellow", muted="grey")
    assert "esc para cancelar" in slow.plain
    assert any("yellow" in str(s.style) for s in slow.spans)
    many = [*one, Activity("tree:x", "tree", "cargando x", 100.5)]
    assert activity_text(many, 101, "|", info="", warn="", muted="").plain.startswith(
        "| 2 en curso"
    )
    assert activity_text([], 1, "|", info="", warn="", muted="").plain == ""


def test_actividad_principal_y_texto_abreviado():
    items = [Activity("t", "tree", "a", 1.0), Activity("q", "query", "b", 5.0)]
    assert primary(items).key == "q"
    assert primary([]) is None
    assert abbreviate("SELECT  *\n FROM   t") == "SELECT * FROM t"
    assert len(abbreviate("x" * 200)) == 40 and abbreviate("x" * 200).endswith("…")


def test_exportacion_muestra_filas_y_velocidad():
    assert export_speed(12400, 4.0) == "12 400 filas · 3 100 filas/s"
    assert export_speed(0, 0.1) == "0 filas"


# ------------------------------------------------------------------ avisos


def test_politica_de_avisos():
    assert toasts.timeout_for("information") == 2.5
    assert toasts.timeout_for("warning") == 6.0
    assert toasts.timeout_for("error") == 10.0
    assert toasts.timeout_for("information", 4) == 4
    assert toasts.mergeable("information") and toasts.mergeable("warning")
    assert not toasts.mergeable("error")
    assert toasts.merged_text("200 filas", 3) == "200 filas ×3"
    live = [
        SimpleNamespace(severity="error", raised_at=1),
        SimpleNamespace(severity="information", raised_at=3),
        SimpleNamespace(severity="information", raised_at=2),
    ]
    assert toasts.pick_victim(live).raised_at == 2
    errors = [SimpleNamespace(severity="error", raised_at=t) for t in (5, 4)]
    assert toasts.pick_victim(errors).raised_at == 4


# ------------------------------------------------------------------ iconos y contraste


def test_iconos_de_marca_ocupan_una_celda_en_ambos_modos():
    for state, (name, _var) in LOOK.items():
        if state is MarkState.RUNNING:
            continue
        for mode in ("unicode", "ascii"):
            glyph = T.icon(name, mode)
            assert glyph and cell_len(glyph) == 1, (name, mode)
    for mode in ("unicode", "ascii"):
        assert {cell_len(T.spinner_frame(i, mode)) for i in range(12)} == {1}
    assert [T.icon(n, "ascii") for n in ("mark-ok", "mark-err", "mark-warn", "mark-cancel")] == [
        "v",
        "x",
        "!",
        "-",
    ]


def test_el_spinner_da_la_vuelta():
    frames = {T.spinner_frame(i) for i in range(30)}
    assert len(frames) == 10


@pytest.mark.parametrize("name", T.CATPPUCCIN)
def test_contraste_de_marcas_y_tiempo_atenuado_sobre_editor_y_resalte(name):
    th = T.canonical_theme(BUILTIN_THEMES[name])
    pal = T.palette_of(th)
    variables = T.tdb_variables(th)
    bgs = (
        pal.surface,
        T.cursor_line_bg(pal),
        T.statement_bg(pal),
        T.cursor_statement_bg(pal),
    )
    for _state, (_icon, var) in LOOK.items():
        color = T.Color.parse(variables[var])
        for bg in bgs:
            assert T.contrast(color, bg) >= 4.5, (name, var, bg.hex6)


@pytest.mark.parametrize("name", T.CATPPUCCIN)
def test_el_resalte_es_sutil_y_distinto_de_la_superficie(name):
    pal = T.palette_of(T.canonical_theme(BUILTIN_THEMES[name]))
    bg = T.statement_bg(pal)
    assert bg.hex6 != pal.surface.hex6
    assert T.contrast(pal.text, bg) >= 4.5
    assert T.contrast(pal.text, T.cursor_statement_bg(pal)) >= 4.5


def test_todos_los_estados_en_vuelo_estan_definidos():
    assert IN_FLIGHT == {MarkState.QUEUED, MarkState.WAITING, MarkState.RUNNING}
    assert set(LOOK) == set(MarkState)


def test_gate_sample_se_importa_para_las_pruebas_parametrizadas():
    assert gate_sample(range(5), 2) in ([0, 1], [0, 1, 2, 3, 4])


def test_marcar_un_script_de_2000_sentencias_es_lineal():
    """Regresión: `touch` recontaba saltos de línea por marca y 2000 sentencias congelaban 10 s."""
    import time

    from tdb_tui.marks import MarkBoard, MarkState, RunMarks

    script = "\n".join(f"insert into t values ({n});" for n in range(2000))  # noqa: S608
    statements, pos = [], 0
    for line in script.split("\n"):
        statements.append(
            Statement(text=line[:-1], kind=StatementKind.INSERT, start=pos, end=pos + len(line) - 1)
        )
        pos += len(line) + 1
    board = MarkBoard(text=script)
    t0 = time.perf_counter()
    RunMarks(board, script).show_plan(statements)
    assert time.perf_counter() - t0 < 1.5
    assert len(board.marks) == 2000 and board.marks[1999].row == 1999
    assert all(m.state is MarkState.QUEUED for m in board.marks)
