# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# La puerta elige bien qué probar y no usa nada que falte en el bash 3.2 de macOS.
import gc
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = (ROOT / "scripts" / "gate.sh", ROOT / "scripts" / "install_check.sh")
BASH4 = re.compile(
    r"declare\s+-[A-Za-z]*A|\bmapfile\b|\breadarray\b|\$\{\w+(,,|\^\^)|\bcoproc\b|&>>"
)


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_los_scripts_del_ci_no_usan_construcciones_de_bash_4(script):
    code = "\n".join(
        line
        for line in script.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )
    assert BASH4.findall(code) == []


def run_gate(tmp_path, changed: list[str], *args: str, cores: str = "24") -> list[str]:
    """Corre la puerta con `uv`, `git` y `getconf` falsos; devuelve las llamadas a `uv`."""
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    log = tmp_path / "uv.log"
    log.write_text("", encoding="utf-8")
    files = "".join(f"{name}\\n" for name in changed)
    for name, body in {
        "uv": f'echo "$*" >> "{log}"',
        "git": f'case "$*" in *--cached*) printf "{files}" ;; esac',
        "getconf": f"echo {cores}",
    }.items():
        path = fake / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("TDB_", "GIT_"))}
    env["PATH"] = f"{fake}:{env['PATH']}"
    done = subprocess.run(  # noqa: S603
        ["bash", str(ROOT / "scripts" / "gate.sh"), *args],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        timeout=4,
    )
    assert done.returncode == 0, done.stderr
    return [line for line in log.read_text(encoding="utf-8").splitlines() if "pytest" in line]


def test_un_cambio_corre_ese_servicio_y_sus_dependientes(tmp_path):
    calls = run_gate(tmp_path, ["services/config/src/x.py", "services/vimedit/README.md"])
    assert calls == [
        "run pytest -q -n 8 services/config services/importer services/session "
        "services/tui services/vimedit"
    ]


def test_contratos_o_all_corren_todo_y_full_anade_las_de_tiempo(tmp_path):
    assert run_gate(tmp_path, ["contracts/src/x.py"]) == ["run pytest -q -n 8"]
    full = run_gate(tmp_path, [], "--full", cores="2")
    assert full[0] == "run pytest -q -n 2" and "-m timing" in full[1]


def test_sin_cambios_con_pruebas_solo_pasa_lint(tmp_path):
    assert run_gate(tmp_path, ["docs/USO.md"]) == []


def test_el_ci_da_margen_a_las_maquinas_lentas():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "PYTEST_TIMEOUT:" in ci and "TDB_TEST_SCALE:" in ci


@pytest.mark.timing
def test_las_pruebas_de_tiempo_miden_con_el_monton_congelado():
    assert gc.get_freeze_count() > 0
