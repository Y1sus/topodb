# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta del mapeo DataGrip -> tdb sobre el fixture sintético.
import pytest
from importer_support import FAKE_HOME, by_name, copy_fixture
from tdb_contracts import Connection, Engine, TunnelKind
from tdb_importer import import_datagrip


@pytest.fixture
def result(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    idea, ssh = copy_fixture(tmp_path / "p")
    return import_datagrip(idea, ssh_configs=ssh)


def test_conteos_basicos(result):
    r = result.report
    assert len(result.connections) == 9
    assert len(r.imported) == 9
    assert [s.name for s in r.skipped] == ["Oracle Vieja", "Sin Usuario"]


def test_motor_por_driver_ref(result):
    assert by_name(result, "Local MySQL").engine is Engine.MYSQL
    assert by_name(result, "PG Local").engine is Engine.POSTGRESQL
    assert by_name(result, "Maria Local").engine is Engine.MARIADB


def test_driver_desconocido_se_salta_con_motivo(result):
    skipped = {s.name: s.reason for s in result.report.skipped}
    assert "driver no soportado" in skipped["Oracle Vieja"]


def test_usuario_vacio_se_salta(result):
    skipped = {s.name: s.reason for s in result.report.skipped}
    assert skipped["Sin Usuario"] == "usuario vacío"


def test_host_puerto_y_defaults(result):
    maria = by_name(result, "Maria Local")
    assert (maria.host, maria.port) == ("localhost", 3307)
    assert by_name(result, "Dev SSH Key").port == 3306
    assert by_name(result, "Prod Password SSH").port == 5432


def test_database_solo_si_la_url_trae_ruta(result):
    assert by_name(result, "PG Local").database == "postgres"
    assert by_name(result, "Local MySQL").database is None
    assert by_name(result, "Prod OpenSSH").database == "ventas"
    assert by_name(result, "Prod Password SSH").database == "app"


def test_grupo_carpeta_y_ambiente(result):
    c = by_name(result, "Dev SSH Key")
    assert (c.folder, c.environment) == ("Develop", "develop")
    assert by_name(result, "Staging X").environment == "staging"
    assert by_name(result, "Prod OpenSSH").environment == "production"


def test_ambientes_colores_y_politica(result):
    envs = {e.name: e for e in result.environments}
    assert {k: v.color for k, v in envs.items()} == {
        "local": "green",
        "develop": "yellow",
        "production": "red",
        "staging": "cyan",
    }
    assert all(e.policy == e.name for e in envs.values())


def test_secret_ref_y_ids_unicos(result):
    ids = [c.id for c in result.connections]
    assert len(set(ids)) == len(ids)
    assert "local-mysql" in ids
    assert "local-mysql-2" in ids
    assert all(c.secret_ref.ref == f"tdb/{c.id}" for c in result.connections)


def test_tunel_key_pair_expande_user_home(result):
    ssh = by_name(result, "Dev SSH Key").tunnel.ssh
    assert ssh.host == "bastion.example.test"
    assert ssh.port == 2222
    assert ssh.user == "deploy"
    assert ssh.identity_file == f"{FAKE_HOME}/.ssh/dev_key"
    assert by_name(result, "Dev SSH Key").tunnel.kind is TunnelKind.SSH


def test_tunel_open_ssh_usa_alias_sin_identidad(result):
    ssh = by_name(result, "Prod OpenSSH").tunnel.ssh
    assert ssh.host == "prod-bastion"
    assert ssh.identity_file is None
    assert ssh.user is None


def test_ssh_con_password_sin_tunel_y_advertencia(result):
    c = by_name(result, "Prod Password SSH")
    assert c.tunnel.kind is TunnelKind.NONE
    assert any("Prod Password SSH" in w and "contraseña" in w for w in result.report.warnings)


def test_config_ssh_inexistente_sin_tunel_y_advertencia(result):
    c = by_name(result, "Prod Missing Cfg")
    assert c.tunnel.kind is TunnelKind.NONE
    assert any("Prod Missing Cfg" in w and "inexistente" in w for w in result.report.warnings)


def test_items_del_reporte(result):
    items = {i.name: i for i in result.report.imported}
    assert items["Dev SSH Key"].has_tunnel
    assert not items["Local MySQL"].has_tunnel
    assert items["PG Local"].engine == "postgresql"
    assert items["PG Local"].group == "Local"


def test_remarks_solo_se_cuentan(result):
    assert result.report.remarks_count == 1
    assert all("nota" not in repr(c) for c in result.connections)


def test_todos_validan_contra_el_contrato(result):
    for c in result.connections:
        assert Connection.from_dict(c.to_dict()) == c


def test_variante_local_por_equipo(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    idea, ssh = copy_fixture(tmp_path / "p")
    text = (idea / "dataSources.local.xml").read_text()
    (idea / "dataSources.local-Equipo.xml").write_text(text.replace(">root<", ">otro<"))
    res = import_datagrip(idea, ssh_configs=ssh, local_file="dataSources.local-Equipo.xml")
    assert by_name(res, "Local MySQL").user == "otro"


def test_local_file_con_ruta_se_rechaza(tmp_path):
    from tdb_importer import DataGripFileError

    idea, ssh = copy_fixture(tmp_path / "p")
    with pytest.raises(DataGripFileError):
        import_datagrip(idea, ssh_configs=ssh, local_file="../x.xml")


def test_local_inexistente_advierte_y_salta_todo(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    (idea / "dataSources.local.xml").unlink()
    res = import_datagrip(idea, ssh_configs=ssh)
    assert res.connections == ()
    assert len(res.report.skipped) == 11
    assert any("no existe" in w for w in res.report.warnings)


def test_ssh_configs_por_defecto_toma_el_mas_reciente(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    idea, ssh = copy_fixture(tmp_path / "p")
    for ver, mtime in (("DataGrip2025.1", 1_000_000), ("DataGrip2026.2", 2_000_000)):
        d = home / ".config" / "JetBrains" / ver / "options"
        d.mkdir(parents=True)
        target = d / "sshConfigs.xml"
        target.write_text(ssh.read_text() if ver.endswith("2") else "<application/>")
        import os

        os.utime(target, (mtime, mtime))
    res = import_datagrip(idea)
    assert by_name(res, "Dev SSH Key").tunnel.kind is TunnelKind.SSH


def test_ssh_configs_explicito_inexistente_es_error(tmp_path):
    from tdb_importer import DataGripFileError

    idea, _ = copy_fixture(tmp_path / "p")
    with pytest.raises(DataGripFileError):
        import_datagrip(idea, ssh_configs=tmp_path / "nope.xml")


def test_url_con_ipv6_se_importa_con_el_host_sin_corchetes(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    p = idea / "dataSources.xml"
    p.write_text(
        p.read_text().replace("jdbc:mysql://localhost:3306<", "jdbc:mysql://[::1]:3306<", 1)
    )
    res = import_datagrip(idea, ssh_configs=ssh)
    assert "Local MySQL" not in {s.name for s in res.report.skipped}
    assert [c.host for c in res.connections if c.name == "Local MySQL"].count("::1") == 1


def test_auth_type_ausente_es_key_pair_por_defecto(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    idea, ssh = copy_fixture(tmp_path / "p")
    ssh.write_text(ssh.read_text().replace(' authType="KEY_PAIR"', ""))
    res = import_datagrip(idea, ssh_configs=ssh)
    c = by_name(res, "Dev SSH Key")
    assert c.tunnel.kind is TunnelKind.SSH
    assert c.tunnel.ssh.identity_file == f"{FAKE_HOME}/.ssh/dev_key"


def test_auth_type_desconocido_salta_la_conexion(tmp_path):
    idea, ssh = copy_fixture(tmp_path / "p")
    ssh.write_text(ssh.read_text().replace('authType="KEY_PAIR"', 'authType="RARO"'))
    res = import_datagrip(idea, ssh_configs=ssh)
    skipped = {s.name: s.reason for s in res.report.skipped}
    assert "autenticación SSH no soportado" in skipped["Dev SSH Key"]
