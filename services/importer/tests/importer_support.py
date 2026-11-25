# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Utilidades de las pruebas del importer: fixture copiable y generador sintético del eval.
import importlib.util
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
FIXTURE = HERE / "fixtures" / "basic"
FAKE_HOME = "/home/tester"
CANARY_SSH = "PWD-CANARY-ssh"

_spec = importlib.util.spec_from_file_location("importer_synth", HERE.parent / "evals" / "synth.py")
assert _spec and _spec.loader
synth = importlib.util.module_from_spec(_spec)
sys.modules["importer_synth"] = synth
_spec.loader.exec_module(synth)


def copy_fixture(dest: Path) -> tuple[Path, Path]:
    shutil.copytree(FIXTURE, dest)
    return dest / ".idea", dest / "sshConfigs.xml"


def by_name(result, name):
    return next(c for c in result.connections if c.name == name)
