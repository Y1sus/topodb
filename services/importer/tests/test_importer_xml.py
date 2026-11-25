# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de XML hostil: mal formado, entidades externas, DTD y archivos ausentes.
import pytest
from importer_support import copy_fixture
from tdb_importer import DataGripFileError, import_datagrip

XXE = (
    '<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]><project a="&x;"/>'
)
BOMB = (
    '<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
    '<project a="&b;"/>'
)


@pytest.mark.parametrize("target", ["dataSources.xml", "dataSources.local.xml"])
@pytest.mark.parametrize("body", ["<project><component>", "", "no es xml", XXE, BOMB])
def test_xml_hostil_da_error_claro_sin_traceback(tmp_path, target, body):
    idea, ssh = copy_fixture(tmp_path / "p")
    (idea / target).write_text(body)
    with pytest.raises(DataGripFileError) as exc:
        import_datagrip(idea, ssh_configs=ssh)
    msg = str(exc.value)
    assert target in msg
    assert "Traceback" not in msg
    assert str(tmp_path) not in msg


def test_ssh_configs_mal_formado(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    ssh.write_text("<application>")
    with pytest.raises(DataGripFileError, match="sshConfigs.xml"):
        import_datagrip(idea, ssh_configs=ssh)


def test_entidad_externa_no_se_resuelve_ni_filtra_contenido(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    (idea / "dataSources.xml").write_text(XXE)
    with pytest.raises(DataGripFileError) as exc:
        import_datagrip(idea, ssh_configs=ssh)
    assert "root:" not in str(exc.value)


def test_data_sources_ausente(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    (idea / "dataSources.xml").unlink()
    with pytest.raises(DataGripFileError, match="no existe"):
        import_datagrip(idea, ssh_configs=ssh)


def test_archivo_demasiado_grande(tmp_path, monkeypatch):
    import tdb_importer.xmlio as xmlio

    idea, ssh = copy_fixture(tmp_path / "p")
    monkeypatch.setattr(xmlio, "MAX_BYTES", 10)
    with pytest.raises(DataGripFileError, match="grande"):
        import_datagrip(idea, ssh_configs=ssh)


def test_proyecto_sin_data_sources(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    (idea / "dataSources.xml").write_text("<project/>")
    res = import_datagrip(idea, ssh_configs=ssh)
    assert res.connections == ()
    assert res.report.skipped == ()
