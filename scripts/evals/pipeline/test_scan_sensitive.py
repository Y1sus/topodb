# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta (sin red) del escáner de datos reales, con fuentes sintéticas.
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import scan_sensitive as s  # noqa: E402

XML = """<project><component>
<data-source name="Ventas Ficticia"><jdbc-url>jdbc:mysql://db.ejemplo.test:3306/ventas_demo</jdbc-url>
<user-name>operador_demo</user-name></data-source>
<data-source name="local"><jdbc-url>jdbc:mysql://localhost:3306</jdbc-url><user-name>root</user-name>
</data-source>
<sshConfig host="salto.ejemplo.test" username="tunelero" keyPath="/home/x/.ssh/llave_demo.pem"/>
</component></project>"""
TOML = '[[connections]]\nname = "Almacen Demo"\nhost = "pg.ejemplo.test"\nport = 5432\n'


@pytest.fixture(autouse=True)
def _repo_ajeno(monkeypatch):
    """En un hook, git exporta GIT_DIR y GIT_INDEX_FILE: apuntarían al repo real."""
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)


def test_terms_come_from_xml_and_toml_without_generic_values(tmp_path):
    (tmp_path / "dataSources.xml").write_text(XML, encoding="utf-8")
    (tmp_path / "connections.toml").write_text(TOML, encoding="utf-8")
    terms = s.collect([tmp_path / "dataSources.xml", tmp_path / "connections.toml"])
    assert {
        "db.ejemplo.test",
        "ventas_demo",
        "operador_demo",
        "Ventas Ficticia",
        "salto.ejemplo.test",
        "tunelero",
        "llave_demo.pem",
        "pg.ejemplo.test",
        "Almacen Demo",
    } <= terms
    assert not terms & {"local", "localhost", "root"}


def test_scan_reads_the_index_and_reports_only_counts(tmp_path):
    def run(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)  # noqa: S603, S607

    run("init", "-q")
    (tmp_path / "limpio.md").write_text("sin datos: operador_demostracion\n", encoding="utf-8")
    (tmp_path / "fuga.md").write_text("host DB.ejemplo.test y operador_demo\n", encoding="utf-8")
    run("add", "limpio.md", "fuga.md")
    (tmp_path / "fuga.md").write_text("corregido solo en el árbol de trabajo\n", encoding="utf-8")
    assert s.scan(tmp_path, {"db.ejemplo.test", "operador_demo"}) == {"fuga.md": 2}


def test_local_ignore_list_is_read_and_missing_file_ignores_nothing(tmp_path):
    assert s.ignored(tmp_path) == set()
    (tmp_path / ".git" / "info").mkdir(parents=True)
    text = "# propios\n Palabra_Demo \n\n"
    (tmp_path / ".git" / "info" / "scan-ignore").write_text(text, encoding="utf-8")
    assert s.ignored(tmp_path) == {"palabra_demo"}


def test_no_sources_is_an_error_not_a_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert s.main([]) == 2
