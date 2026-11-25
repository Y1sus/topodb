# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de referencias Environment.policy -> policies.toml y de load_dir.
import pytest
from tdb_config import (
    Config,
    ConfigError,
    check_references,
    load,
    load_dir,
    loads_policies,
    save,
    save_policies,
)
from tdb_config_samples import VALID, env
from tdb_contracts import SCHEMA_VERSION

POLS = f"""\
schema_version = {SCHEMA_VERSION}
[policies.relaxed]
ddl = "confirm"
[policies.strict]
read_only = true
"""


def put(tmp_path, conn_text=VALID, pol_text=POLS):
    (tmp_path / "connections.toml").write_text(conn_text)
    if pol_text is not None:
        (tmp_path / "policies.toml").write_text(pol_text)


def test_referencias_ok():
    cfg = Config(environments=(env("a"),))
    check_references(cfg, loads_policies("[policies.p]\n"))


def test_referencia_colgante_sin_texto():
    with pytest.raises(ConfigError) as info:
        check_references(Config(environments=(env("a"),)), {})
    assert info.value.path == "environments[0].policy"
    assert info.value.line is None
    assert "política inexistente: p" in info.value.message


def test_config_vacia_no_exige_politicas():
    check_references(Config(), {})


def test_load_dir_ok(tmp_path):
    put(tmp_path)
    cfg, pols = load_dir(tmp_path)
    assert [e.policy for e in cfg.environments] == ["relaxed", "strict"]
    assert set(pols) == {"relaxed", "strict"}


def test_load_dir_referencia_colgante_con_linea(tmp_path):
    text = VALID.replace('policy = "strict"', 'policy = "estricta"')
    put(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_dir(tmp_path)
    e = info.value
    assert e.file == "connections.toml"
    assert e.path == "environments[1].policy"
    assert e.line == text.split("\n").index('policy = "estricta"') + 1
    assert str(e).startswith(f"connections.toml:{e.line}: environments[1].policy: ")


def test_load_dir_sin_policies_toml_y_con_ambientes_falla(tmp_path):
    put(tmp_path, pol_text=None)
    with pytest.raises(ConfigError, match="política inexistente: relaxed"):
        load_dir(tmp_path)


def test_load_dir_directorio_vacio(tmp_path):
    assert load_dir(tmp_path) == (Config(), {})


def test_load_dir_solo_policies(tmp_path):
    put(tmp_path, conn_text="", pol_text=POLS)
    (tmp_path / "connections.toml").unlink()
    cfg, pols = load_dir(tmp_path)
    assert cfg == Config() and len(pols) == 2


def test_load_dir_error_de_policies_conserva_su_archivo(tmp_path):
    put(tmp_path, pol_text=POLS.replace("ddl", "dll"))
    with pytest.raises(ConfigError) as info:
        load_dir(tmp_path)
    assert info.value.file == "policies.toml"
    assert (info.value.line, info.value.path) == (3, "policies.relaxed.dll")


def test_load_dir_error_de_connections_gana_si_es_sintaxis(tmp_path):
    put(tmp_path, conn_text=f"schema_version = {SCHEMA_VERSION}\n[[connections]\n")
    with pytest.raises(ConfigError) as info:
        load_dir(tmp_path)
    assert info.value.file == "connections.toml"


def test_load_de_connections_no_exige_policies(tmp_path):
    put(tmp_path, pol_text=None)
    assert load(tmp_path / "connections.toml").environments


def test_ida_y_vuelta_en_directorio(tmp_path):
    put(tmp_path)
    cfg, pols = load_dir(tmp_path)
    save(tmp_path / "connections.toml", cfg)
    save_policies(tmp_path / "policies.toml", pols)
    assert load_dir(tmp_path) == (cfg, pols)


def test_referencia_con_clave_unica_en_linea_con_comentario(tmp_path):
    text = VALID.replace('policy = "relaxed"', 'policy = "ghost"  # nombre mal escrito')
    put(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_dir(tmp_path)
    assert info.value.line == text.split("\n").index('policy = "ghost"  # nombre mal escrito') + 1


def test_referencia_colgante_en_archivo_guardado_por_tdb_apunta_al_elemento(tmp_path):
    cfg = Config(environments=(env("a"), env("b")))
    save(tmp_path / "connections.toml", cfg)
    text = (tmp_path / "connections.toml").read_text()
    assert "environments = [" in text
    with pytest.raises(ConfigError) as info:
        load_dir(tmp_path)
    assert info.value.path == "environments[0].policy"
    assert info.value.line == text.split("\n").index("environments = [") + 2
