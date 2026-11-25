# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta: ninguna contraseña (canario) llega al resultado, reporte, TOML ni salida.
# ruff: noqa: S311
import io
import json
import random
from contextlib import redirect_stderr, redirect_stdout

from importer_support import CANARY_SSH, FAKE_HOME, copy_fixture, synth
from tdb_contracts import FORBIDDEN_KEYS
from tdb_importer import apply_import, import_datagrip
from tdb_importer.cli import main
from tdb_importer.report import to_json, to_text


def _all_text(tmp_path):
    out = []
    for p in tmp_path.rglob("*"):
        if p.is_file() and "fixtures" not in p.parts and p.suffix in (".toml", ".bak"):
            out.append(p.read_text())
    return "\n".join(out)


def test_canario_sintetico_no_aparece_en_ninguna_salida(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    rng = random.Random(3)
    items, cfgs = synth.random_project(rng, 1)
    idea, ssh = synth.write_project(tmp_path / "p", items, cfgs)
    assert synth.CANARY in (idea / "dataSources.local.xml").read_text()
    res = import_datagrip(idea, ssh_configs=ssh)
    assert res.connections
    cfg = tmp_path / "cfg"
    rep = apply_import(res, cfg)
    blob = "\n".join(
        [
            repr(res),
            repr(rep),
            to_text(res.report, rep),
            json.dumps(to_json(res.report, rep)),
            _all_text(tmp_path / "cfg"),
        ]
    )
    assert synth.CANARY not in blob


def test_password_ssh_del_fixture_no_se_importa(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    idea, ssh = copy_fixture(tmp_path / "p")
    assert CANARY_SSH in ssh.read_text()
    res = import_datagrip(idea, ssh_configs=ssh)
    rep = apply_import(res, tmp_path / "cfg")
    blob = repr(res) + repr(rep) + to_text(res.report, rep) + _all_text(tmp_path / "cfg")
    assert CANARY_SSH not in blob


def test_cli_no_imprime_canarios(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    rng = random.Random(4)
    items, cfgs = synth.random_project(rng, 2)
    idea, ssh = synth.write_project(tmp_path / "p", items, cfgs)
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        main(["--idea-dir", str(idea), "--ssh-configs", str(ssh), "--json"])
    assert synth.CANARY not in out.getvalue() + err.getvalue()


def test_ningun_contrato_guarda_claves_de_contrasena(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    idea, ssh = copy_fixture(tmp_path / "p")
    res = import_datagrip(idea, ssh_configs=ssh)
    for c in res.connections:
        assert not FORBIDDEN_KEYS & {k.lower() for k in c.to_dict()}
        assert c.secret_ref is not None
        assert c.secret_ref.ref == f"tdb/{c.id}"
