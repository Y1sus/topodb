# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Canario de versión: las partes internas de Textual que usa topodb siguen donde se esperan.
"""Si falla al subir Textual, revisa el módulo que se nombra en cada caso antes de aceptar la
versión: sin esta prueba el fallo sería silencioso (no se resalta, no se aparta, se cuelga)."""

import inspect

from textual._animator import Animator
from textual.app import App
from textual.widgets import DataTable, Footer, Tabs, TextArea

USED = [
    (DataTable, "_render_cell", "grid_select.py"),
    (Animator, "wait_until_complete", "tests/pilot_guard.py"),
    (Animator, "wait_for_idle", "tests/pilot_guard.py"),
    (App, "_check_bindings", "vim_actions.py"),
    (TextArea, "_end_mouse_selection", "widgets.py"),
    (Tabs, "_highlight_active", "app.py"),
]


def test_los_metodos_internos_siguen_existiendo():
    missing = [
        f"{owner.__name__}.{name}: revisa {module}"
        for owner, name, module in USED
        if not callable(getattr(owner, name, None))
    ]
    assert missing == []


def test_la_firma_del_pintado_de_celdas_no_cambio():
    assert list(inspect.signature(DataTable._render_cell).parameters)[1:] == [
        "row_index",
        "column_index",
        "base_style",
        "width",
        "cursor",
        "hover",
    ]


def test_las_caches_de_linea_y_fila_siguen_en_la_tabla():
    table = DataTable()
    for name in ("_row_render_cache", "_line_cache"):
        assert hasattr(getattr(table, name, None), "clear"), f"{name}: revisa grid_select.py"


def test_el_pie_marca_la_tecla_de_la_paleta_con_la_misma_clase():
    source = inspect.getsource(Footer.compose)
    assert '"-command-palette"' in source, "revisa vim_footer.py"


def test_la_app_sigue_diciendo_si_corre_con_running():
    assert "self._running = False" in inspect.getsource(App._shutdown), "revisa pilot_guard.py"
