# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Empaquetado: todo paquete va en el wheel y los comandos apuntan a funciones reales.
import importlib
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CFG = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
HATCH = CFG["tool"]["hatch"]["build"]["targets"]["wheel"]


def _src_packages() -> set[str]:
    dirs = [*(ROOT / "services").glob("*/src/tdb_*"), *(ROOT / "contracts" / "src").glob("tdb_*")]
    return {str(d.relative_to(ROOT)) for d in dirs if (d / "__init__.py").is_file()}


def test_el_wheel_incluye_todos_los_paquetes_y_solo_ellos():
    assert set(HATCH["only-include"]) == _src_packages()


def test_cada_src_tiene_su_mapeo_a_la_raiz():
    mapped = set(HATCH["sources"])
    assert mapped == {p.rsplit("/", 1)[0] for p in _src_packages()}


def test_los_comandos_apuntan_a_funciones_que_existen():
    for name, target in CFG["project"]["scripts"].items():
        module, func = target.split(":")
        assert callable(getattr(importlib.import_module(module), func)), name


def test_el_pythonpath_de_pytest_cubre_los_mismos_paquetes():
    paths = set(CFG["tool"]["pytest"]["ini_options"]["pythonpath"])
    assert paths == set(HATCH["sources"])
