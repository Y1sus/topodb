# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta del CLI: ensayo en seco, --apply, --merge, JSON y salida sin datos sensibles.
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from importer_support import FAKE_HOME, copy_fixture
from tdb_importer.cli import main

SENSITIVE = [
    "localhost",
    "internal.example",
    "bastion.example.test",
    "prod-bastion",
    "root",
    "pguser",
    "deploy",
    ".ssh",
    "tdb/",
    "dev_key",
]


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    return copy_fixture(tmp_path / "p")


def args(project, *extra):
    idea, ssh = project
    return ["--idea-dir", str(idea), "--ssh-configs", str(ssh), *extra]


def test_ensayo_en_seco_no_escribe_y_sale_0(project, tmp_path, capsys):
    cfg = tmp_path / "cfg"
    assert main(args(project, "--config-dir", str(cfg))) == 0
    out = capsys.readouterr().out
    assert "Ensayo en seco" in out
    assert not cfg.exists()
    assert "mysql 6" in out
    assert "Local 4" in out
    assert "Túnel: con 2, sin 7" in out


def test_stdout_sin_hosts_usuarios_rutas_ni_secretos(project, tmp_path, capsys):
    main(args(project, "--config-dir", str(tmp_path / "cfg")))
    out = capsys.readouterr().out
    for word in SENSITIVE:
        assert word not in out, word
    assert str(tmp_path) not in out
    assert "Oracle Vieja: driver no soportado" in out
    assert "Prod Password SSH" in out


def test_json_sin_datos_sensibles(project, tmp_path, capsys):
    main(args(project, "--json"))
    raw = capsys.readouterr().out
    data = json.loads(raw)
    assert data["counts"]["imported"] == 9
    assert data["counts"]["with_tunnel"] == 2
    assert data["applied"] is False
    for word in SENSITIVE:
        assert word not in raw, word
    assert set(data["connections"][0]) == {"name", "engine", "group", "tunnel"}


def test_apply_escribe(project, tmp_path, capsys):
    cfg = tmp_path / "cfg"
    assert main(args(project, "--apply", "--config-dir", str(cfg))) == 0
    out = capsys.readouterr().out
    assert "Importación aplicada" in out
    assert (cfg / "connections.toml").exists()
    assert (cfg / "policies.toml").exists()
    for word in SENSITIVE:
        assert word not in out, word


def test_apply_sin_merge_sobre_existente_sale_2(project, tmp_path, capsys):
    cfg = tmp_path / "cfg"
    main(args(project, "--apply", "--config-dir", str(cfg)))
    capsys.readouterr()
    assert main(args(project, "--apply", "--config-dir", str(cfg))) == 2
    cap = capsys.readouterr()
    assert "ya existe" in cap.err
    assert "Traceback" not in cap.err


def test_apply_merge_y_no_policies(project, tmp_path, capsys):
    cfg = tmp_path / "cfg"
    assert main(args(project, "--apply", "--no-policies", "--config-dir", str(cfg))) == 0
    assert not (cfg / "policies.toml").exists()
    assert main(args(project, "--apply", "--merge", "--no-policies", "--config-dir", str(cfg))) == 0
    assert "duplicadas omitidas: 9" in capsys.readouterr().out


def test_xml_roto_sale_2_sin_traceback(project, capsys):
    (project[0] / "dataSources.xml").write_text("<x>")
    assert main(args(project)) == 2
    err = capsys.readouterr().err
    assert "error:" in err
    assert "Traceback" not in err


def test_local_file_variante(project, capsys):
    (project[0] / "dataSources.local-Otro.xml").write_text("<project/>")
    assert main(args(project, "--local-file", "dataSources.local-Otro.xml")) == 0
    assert "Conexiones: 0 importables de 11" in capsys.readouterr().out


def test_python_m_tdb_importer(project, tmp_path):
    src = Path(__file__).parents[1] / "src"
    env = {**os.environ, "PYTHONPATH": str(src), "HOME": FAKE_HOME}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "tdb_importer", *args(project, "--json")],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["counts"]["imported"] == 9


def test_no_policies_avisa_en_la_salida(project, tmp_path, capsys):
    main(args(project, "--apply", "--no-policies", "--config-dir", str(tmp_path / "cfg")))
    assert "AVISO: no existe policies.toml" in capsys.readouterr().out


def test_nombres_con_control_no_llegan_crudos_a_la_terminal(project, capsys):
    p = project[0] / "dataSources.xml"
    p.write_text(p.read_text().replace('name="PG Local"', 'name="PG &#27;[31mX"'))
    (project[0] / "dataSources.local.xml").write_text(
        (project[0] / "dataSources.local.xml")
        .read_text()
        .replace('name="PG Local"', 'name="PG &#27;[31mX"')
    )
    main(args(project))
    assert "\x1b" not in capsys.readouterr().out
