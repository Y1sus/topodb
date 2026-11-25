# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de add/update/remove puros y del árbol de carpetas.
import dataclasses

import pytest
from tdb_config import (
    Config,
    ConfigError,
    add_connection,
    folder_tree,
    remove_connection,
    update_connection,
)
from tdb_config_samples import conn, env


@pytest.fixture
def cfg():
    return Config((env(),), (conn("a"), conn("b")))


def test_add_no_muta(cfg):
    new = add_connection(cfg, conn("c"))
    assert [c.id for c in new.connections] == ["a", "b", "c"]
    assert [c.id for c in cfg.connections] == ["a", "b"]


def test_add_id_duplicado(cfg):
    with pytest.raises(ConfigError, match="id duplicado"):
        add_connection(cfg, conn("a"))


def test_add_ambiente_inexistente(cfg):
    with pytest.raises(ConfigError, match="ambiente inexistente"):
        add_connection(cfg, conn("c", environment="ghost"))


def test_update_conserva_posicion(cfg):
    new = update_connection(cfg, conn("a", name="Nuevo"))
    assert [c.name for c in new.connections] == ["Nuevo", "B"]
    assert cfg.connections[0].name == "A"


def test_update_inexistente(cfg):
    with pytest.raises(ConfigError, match="conexión inexistente"):
        update_connection(cfg, conn("zzz"))


def test_update_ambiente_invalido(cfg):
    with pytest.raises(ConfigError, match="ambiente inexistente"):
        update_connection(cfg, conn("a", environment="ghost"))


def test_remove(cfg):
    new = remove_connection(cfg, "a")
    assert [c.id for c in new.connections] == ["b"]
    assert len(cfg.connections) == 2
    with pytest.raises(ConfigError):
        remove_connection(cfg, "zzz")


def test_config_inmutable(cfg):
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.connections = ()


def test_folder_tree_anidado_y_ordenado():
    conns = [
        conn("z1", name="zeta", folder="Production/Clientes"),
        conn("r1", name="Raíz"),
        conn("a1", name="alfa", folder="Production/Clientes"),
        conn("l1", name="local", folder="Local"),
        conn("p1", name="Beta", folder="Production"),
        conn("d1", name="dev", folder="develop"),
        conn("a0", name="Alfa", folder="Production/Clientes"),
    ]
    root = folder_tree(conns)
    assert [c.id for c in root.connections] == ["r1"]
    assert [f.name for f in root.folders] == ["develop", "Local", "Production"]
    prod = root.folders[2]
    assert prod.path == "Production"
    assert [c.id for c in prod.connections] == ["p1"]
    clientes = prod.folders[0]
    assert (clientes.name, clientes.path) == ("Clientes", "Production/Clientes")
    assert [c.id for c in clientes.connections] == ["a0", "a1", "z1"]


def test_folder_tree_normaliza_separadores():
    root = folder_tree([conn("a", folder="/X//Y /"), conn("b", folder="X/Y")])
    assert [f.path for f in root.folders] == ["X"]
    assert [c.id for c in root.folders[0].folders[0].connections] == ["a", "b"]


def test_folder_tree_vacio():
    root = folder_tree([])
    assert root.folders == () and root.connections == ()


def test_folder_tree_determinista_ante_el_orden_de_entrada():
    items = [conn(f"c{i}", name="n", folder=f"F{i % 3}/S{i % 2}") for i in range(12)]
    assert folder_tree(items) == folder_tree(list(reversed(items)))
