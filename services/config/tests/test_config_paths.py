# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de resolución del directorio de configuración.
from pathlib import Path

from tdb_config import config_dir, connections_path

HOME = Path("/home/x")


def test_tdb_config_dir_gana():
    env = {"TDB_CONFIG_DIR": "/srv/tdb", "XDG_CONFIG_HOME": "/xdg"}
    assert config_dir(env, HOME) == Path("/srv/tdb")


def test_xdg_si_no_hay_tdb():
    assert config_dir({"XDG_CONFIG_HOME": "/xdg"}, HOME) == Path("/xdg/tdb")


def test_home_por_defecto():
    assert config_dir({}, HOME) == Path("/home/x/.config/tdb")


def test_variables_vacias_se_ignoran():
    env = {"TDB_CONFIG_DIR": "", "XDG_CONFIG_HOME": ""}
    assert config_dir(env, HOME) == Path("/home/x/.config/tdb")


def test_xdg_relativa_se_ignora():
    assert config_dir({"XDG_CONFIG_HOME": "rel"}, HOME) == Path("/home/x/.config/tdb")


def test_connections_path(tmp_path):
    assert connections_path(tmp_path) == tmp_path / "connections.toml"
