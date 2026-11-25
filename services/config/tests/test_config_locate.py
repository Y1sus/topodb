# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del localizador de líneas en texto TOML.
from tdb_config import locate

TEXT = """\
# comentario
schema_version = 1

[[connections]]
id = "a"
port = 1

[connections.tunnel]
kind = "ssh"

[connections.tunnel.ssh]
host = "h"
port = 2

[[connections]]
id = "b"
"quoted key" = 3
"""


def test_clave_simple():
    assert locate(TEXT, "connections[0].id") == 5
    assert locate(TEXT, "connections[1].id") == 16


def test_clave_anidada():
    assert locate(TEXT, "connections[0].tunnel.ssh.port") == 13
    assert locate(TEXT, "connections[0].port") == 6


def test_clave_entre_comillas():
    assert locate(TEXT, "connections[1].quoted key") == 17
    assert locate(TEXT, "schema_version") == 2


def test_tabla_exacta():
    assert locate(TEXT, "connections[0].tunnel.ssh") == 11
    assert locate(TEXT, "connections[0].tunnel") == 8


def test_clave_ausente_cae_a_prefijo():
    assert locate(TEXT, "connections[0].tunnel.ssh.user") == 11
    assert locate(TEXT, "connections[0].tunnel.proxy") == 8
    assert locate(TEXT, "connections[1].host") == 15


def test_indice_inexistente_cae_a_la_primera_tabla():
    assert locate(TEXT, "connections[9].id") == 4


def test_ruta_vacia_o_inexistente():
    assert locate(TEXT, "") is None
    assert locate(TEXT, "nada") is None
    assert locate("", "connections[0].id") is None


INLINE = """\
schema_version = 3
environments = [
    { name = "a{", color = "red", policy = "x]" },  # { comentario
    { name = "b", color = "red", policy = "y" },
    { name = 'c}', color = "red", policy = "z" },
]

[[connections]]
id = "k"
"""


def test_arreglo_inline_apunta_a_la_linea_del_elemento():
    assert [locate(INLINE, f"environments[{i}].policy") for i in range(3)] == [3, 4, 5]
    assert locate(INLINE, "environments[1]") == 4


def test_arreglo_inline_fuera_de_rango_cae_a_la_clave():
    assert locate(INLINE, "environments[9].policy") == 2
