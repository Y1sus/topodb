# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de apply_import: .bak, merge, políticas, permisos y ida y vuelta con load_dir.
import stat

import pytest
from importer_support import FAKE_HOME, copy_fixture
from tdb_config import load, load_dir, load_policies
from tdb_contracts import Action, Risk
from tdb_importer import ImportError as ImporterImportError
from tdb_importer import apply_import, import_datagrip


@pytest.fixture
def result(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", FAKE_HOME)
    idea, ssh = copy_fixture(tmp_path / "p")
    return import_datagrip(idea, ssh_configs=ssh)


def mode(path):
    return stat.S_IMODE(path.stat().st_mode)


def test_ida_y_vuelta_exacta(result, tmp_path):
    cfg = tmp_path / "cfg"
    rep = apply_import(result, cfg)
    config, policies = load_dir(cfg)
    assert config.connections == result.connections
    assert config.environments == result.environments
    assert set(policies) == {"local", "develop", "production", "staging"}
    assert set(rep.written) == {"connections.toml", "policies.toml"}
    assert rep.backups == ()
    assert len(rep.added) == 9


def test_permisos_0600(result, tmp_path):
    cfg = tmp_path / "cfg"
    apply_import(result, cfg)
    assert mode(cfg / "connections.toml") == 0o600
    assert mode(cfg / "policies.toml") == 0o600


def test_politicas_por_ambiente(result, tmp_path):
    cfg = tmp_path / "cfg"
    apply_import(result, cfg)
    pol = load_policies(cfg / "policies.toml")
    assert pol["local"].action_for(Risk.DELETE_WITHOUT_WHERE) is Action.CONFIRM
    assert pol["local"].action_for(Risk.DROP) is None
    assert pol["develop"].action_for(Risk.DROP) is Action.CONFIRM
    prod = pol["production"]
    assert prod.action_for(Risk.TRUNCATE) is Action.BLOCK
    assert prod.action_for(Risk.DDL) is Action.CONFIRM_TYPING_NAME
    assert prod.action_for(Risk.UNCLASSIFIED) is Action.BLOCK
    assert prod.action_for(Risk.WRITE) is Action.CONFIRM
    assert pol["staging"].action_for(Risk.UNCLASSIFIED) is Action.BLOCK


def test_sin_merge_aborta_y_no_toca_nada(result, tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    original = "schema_version = 3\n"
    (cfg / "connections.toml").write_text(original)
    with pytest.raises(ImporterImportError, match="ya existe"):
        apply_import(result, cfg)
    assert (cfg / "connections.toml").read_text() == original
    assert not list(cfg.glob("*.bak*"))
    assert not (cfg / "policies.toml").exists()


def test_el_error_es_import_error_estandar(result, tmp_path):
    cfg = tmp_path / "cfg"
    apply_import(result, cfg)
    with pytest.raises(ImportError):
        apply_import(result, cfg)


def test_merge_crea_bak_y_agrega_solo_nuevas(result, tmp_path):
    cfg = tmp_path / "cfg"
    first = type(result)(result.connections[:4], result.environments, result.report)
    apply_import(first, cfg)
    before = (cfg / "connections.toml").read_bytes()
    rep = apply_import(result, cfg, merge=True)
    assert (cfg / "connections.toml.bak").read_bytes() == before
    assert mode(cfg / "connections.toml.bak") == 0o600
    assert "connections.toml.bak" in rep.backups
    assert len(rep.duplicates) == 4
    assert len(rep.added) == 5
    config, _ = load_dir(cfg)
    assert {c.id for c in config.connections} == {c.id for c in result.connections}
    assert len(config.environments) == len({e.name for e in config.environments})


def test_merge_sin_novedades_no_escribe(result, tmp_path):
    cfg = tmp_path / "cfg"
    apply_import(result, cfg)
    before = (cfg / "connections.toml").read_bytes()
    rep = apply_import(result, cfg, merge=True)
    assert rep.written == ()
    assert rep.backups == ()
    assert len(rep.duplicates) == 9
    assert (cfg / "connections.toml").read_bytes() == before


def test_merge_no_pisa_policies_existente(result, tmp_path):
    cfg = tmp_path / "cfg"
    apply_import(result, cfg)
    custom = (cfg / "policies.toml").read_text() + "\n# propia\n"
    (cfg / "policies.toml").write_text(custom)
    first = type(result)(result.connections[:2], result.environments, result.report)
    (cfg / "connections.toml").unlink()
    apply_import(first, cfg)
    assert (cfg / "policies.toml").read_text() == custom
    apply_import(result, cfg, merge=True)
    assert (cfg / "policies.toml").read_text() == custom
    assert (cfg / "policies.toml.bak").read_text() == custom


def test_bak_no_se_pisa_en_importaciones_repetidas(result, tmp_path):
    cfg = tmp_path / "cfg"
    first = type(result)(result.connections[:2], result.environments, result.report)
    apply_import(first, cfg)
    one = (cfg / "connections.toml").read_bytes()
    mid = type(result)(result.connections[:5], result.environments, result.report)
    apply_import(mid, cfg, merge=True)
    apply_import(result, cfg, merge=True)
    assert (cfg / "connections.toml.bak").read_bytes() == one
    assert (cfg / "connections.toml.bak.2").exists()


def test_sin_politicas_con_flag(result, tmp_path):
    cfg = tmp_path / "cfg"
    rep = apply_import(result, cfg, write_policies=False)
    assert rep.written == ("connections.toml",)
    assert not (cfg / "policies.toml").exists()
    assert load(cfg / "connections.toml").connections == result.connections


def test_politica_existente_sin_ambiente_aborta_antes_de_escribir(result, tmp_path):
    from tdb_config import ConfigError

    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "policies.toml").write_text("schema_version = 3\n[policies.local]\nread_only = false\n")
    with pytest.raises(ConfigError):
        apply_import(result, cfg)
    assert not (cfg / "connections.toml").exists()


def test_directorio_de_config_nuevo_con_0700(result, tmp_path):
    cfg = tmp_path / "nuevo" / "tdb"
    apply_import(result, cfg)
    assert mode(cfg) == 0o700


def test_merge_conserva_conexiones_existentes_y_su_orden(result, tmp_path):
    cfg = tmp_path / "cfg"
    first = type(result)(result.connections[3:5], result.environments, result.report)
    apply_import(first, cfg)
    apply_import(result, cfg, merge=True)
    config, _ = load_dir(cfg)
    assert [c.id for c in config.connections[:2]] == [c.id for c in result.connections[3:5]]
