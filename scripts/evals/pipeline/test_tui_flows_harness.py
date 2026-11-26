# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta (sin Docker) de los evals de funcionalidades nuevas de la tui: carril por motor y humo.
import ast
import re
from pathlib import Path

EVALS = Path(__file__).resolve().parents[1]
TEST_FILE = EVALS / "e2e" / "test_tui_flows_eval.py"
RUN = (EVALS / "run_evals.sh").read_text(encoding="utf-8")
SMOKE = re.search(r'^SMOKE_K="([^"]+)"', RUN, re.M).group(1).split(" or ")
IN_SMOKE = (
    "test_tui_flows_grid_edit",
    "test_tui_flows_grid_copy",
    "test_tui_flows_console_db",
    "test_tui_flows_restore",
    "test_tui_flows_warnings",
)


def flows() -> list[ast.FunctionDef]:
    tree = ast.parse(TEST_FILE.read_text(encoding="utf-8"))
    return [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]


def test_each_flow_is_parametrized_by_engine_and_name_carries_none():
    """El carril de run_evals.sh sale del id: un motor en el nombre dejaría la prueba sin correr."""
    found = flows()
    assert len(found) == 8
    for fn in found:
        assert not any(w in fn.name for w in ("mysql", "mariadb", "postgresql", "mongo")), fn.name
        marks = [ast.unparse(d) for d in fn.decorator_list]
        assert any("parametrize('engine'" in m for m in marks), fn.name


def test_smoke_selects_only_the_agreed_flows():
    names = [fn.name for fn in flows()]
    picked = {n for n in names if any(frag in n for frag in SMOKE)}
    assert picked == set(IN_SMOKE)


def test_changed_mode_maps_the_vim_engine_to_its_flow():
    assert 'services/vimedit/*) frag+=("test_tui_flows_vim")' in RUN
    assert "test_tui_flows_vim" in [fn.name for fn in flows()]
