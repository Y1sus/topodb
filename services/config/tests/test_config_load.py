# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de carga, validación, reglas cruzadas y errores con línea.
import pytest
from tdb_config import ConfigError, load, loads
from tdb_config_samples import VALID
from tdb_contracts import SCHEMA_VERSION


def err(text: str) -> ConfigError:
    with pytest.raises(ConfigError) as info:
        loads(text)
    return info.value


def line_of(text: str, needle: str, nth: int = 1) -> int:
    hits = [i for i, ln in enumerate(text.split("\n"), 1) if ln.startswith(needle)]
    return hits[nth - 1]


def test_valido():
    cfg = loads(VALID)
    assert [e.name for e in cfg.environments] == ["develop", "production"]
    assert [c.id for c in cfg.connections] == ["dev-pg", "prod-my"]
    assert cfg.connections[0].tunnel.ssh.port == 2222


def test_archivo_inexistente_es_vacio(tmp_path):
    cfg = load(tmp_path / "nada.toml")
    assert cfg.connections == () and cfg.environments == ()


def test_archivo_vacio_es_vacio(tmp_path):
    p = tmp_path / "connections.toml"
    p.write_text("")
    assert load(p).connections == ()


def test_carga_desde_archivo(tmp_path):
    p = tmp_path / "connections.toml"
    p.write_text(VALID)
    assert len(load(p).connections) == 2


def test_directorio_no_es_archivo(tmp_path):
    with pytest.raises(ConfigError, match="no se pudo leer"):
        load(tmp_path)


def test_no_utf8(tmp_path):
    p = tmp_path / "connections.toml"
    p.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConfigError, match="UTF-8"):
        load(p)


def test_sintaxis_invalida_da_linea():
    e = err('schema_version = 1\n\n[[connections]]\nid = "a\n')
    assert (e.file, e.line, e.path) == ("connections.toml", 4, "")
    assert str(e).startswith("connections.toml:4: ")
    assert "(at line" not in str(e)


def test_sintaxis_invalida_fin_de_documento():
    e = err("schema_version = 1\n[[connections]\n")
    assert e.line is not None and e.line >= 2


def test_str_formato():
    text = VALID.replace("port = 3306", "port = 99999")
    e = err(text)
    assert str(e) == (
        f"connections.toml:{line_of(text, 'port = 99999')}: connections[1].port: "
        "fuera de rango (1..65535)"
    )


def test_ambiente_duplicado():
    text = VALID.replace('name = "production"', 'name = "develop"')
    e = err(text)
    assert e.path == "environments[1].name"
    assert e.line == line_of(text, 'name = "develop"', 2)


def test_id_duplicado():
    text = VALID.replace('id = "prod-my"', 'id = "dev-pg"')
    e = err(text)
    assert e.path == "connections[1].id"
    assert e.line == line_of(text, 'id = "dev-pg"', 2)


def test_ambiente_inexistente():
    text = VALID.replace('environment = "production"', 'environment = "ghost"')
    e = err(text)
    assert e.path == "connections[1].environment"
    assert e.line == line_of(text, 'environment = "ghost"')
    assert "ghost" in e.message


def test_linea_en_segunda_conexion_con_clave_anidada():
    text = VALID.replace("port = 2222", "port = 0")
    e = err(text)
    assert e.path == "connections[0].tunnel.ssh.port"
    assert e.line == line_of(text, "port = 0")


def test_campo_requerido_ausente_apunta_a_la_tabla():
    text = VALID.replace('host = "10.0.0.5"\n', "")
    e = err(text)
    assert e.path == "connections[1].host"
    assert e.line == line_of(text, "[[connections]]", 2)


def test_ssh_requerido_ausente_apunta_al_tunnel():
    text = VALID.replace(
        '[connections.tunnel.ssh]\nhost = "bastion.example.com"\nport = 2222\n', ""
    )
    e = err(text)
    assert e.path == "connections[0].tunnel.ssh"
    assert e.line == line_of(text, "[connections.tunnel]")


def test_campo_desconocido_en_raiz():
    text = VALID.replace(
        f"schema_version = {SCHEMA_VERSION}\n", f"schema_version = {SCHEMA_VERSION}\nextra = 1\n", 1
    )
    e = err(text)
    assert (e.path, e.line) == ("extra", 2)


def test_ambientes_no_lista():
    e = err("environments = 3\n")
    assert (e.path, e.line) == ("environments", 1)


def test_valor_inline_se_localiza_en_la_clave_padre():
    text = (
        VALID.split("[[connections]]")[0]
        + '[[connections]]\nid = "a"\nname = "A"\nengine = "mysql"\nhost = "h"\nport = 1\n'
        + 'user = "u"\nenvironment = "develop"\n'
        + 'tunnel = { kind = "ssh", ssh = { host = "h", port = 0 } }\n'
    )
    e = err(text)
    assert e.path == "connections[0].tunnel.ssh.port"
    assert e.line == line_of(text, "tunnel = {")


def test_claves_con_puntos():
    text = (
        VALID.split("[[connections]]")[0]
        + '[[connections]]\nid = "a"\nname = "A"\nengine = "mysql"\nhost = "h"\nport = 1\n'
        + 'user = "u"\nenvironment = "develop"\ntunnel.kind = "ssh"\ntunnel.ssh.host = "h"\n'
        + "tunnel.ssh.port = 0\n"
    )
    e = err(text)
    assert e.path == "connections[0].tunnel.ssh.port"
    assert e.line == line_of(text, "tunnel.ssh.port")


@pytest.mark.parametrize("key", ["password", "passwd", "pwd", "passphrase", "PASSWORD"])
@pytest.mark.parametrize(
    ("where", "path"),
    [
        ("", "{k}"),
        ("[[connections]]", "connections[0].{k}"),
        ("[connections.tunnel.ssh]", "connections[0].tunnel.ssh.{k}"),
        ("[[environments]]", "environments[0].{k}"),
    ],
)
def test_password_rechazada_en_cualquier_nivel(key, where, path):
    if where == "":
        text = f'{key} = "x"\n' + VALID
        e = err(text)
        assert e.line == 1
    else:
        text = VALID.replace(where, f'{where}\n{key} = "x"', 1)
        e = err(text)
        assert e.line == line_of(text, f'{key} = "x"')
    assert e.path == path.format(k=key)
    assert "contraseñas" in e.message
    assert '"x"' not in str(e)


def test_password_en_arreglo_inline():
    e = err('connections = [{ id = "a", password = "x" }]\n')
    assert e.path == "connections[0].password" and e.line == 1


def test_cadena_multilinea_no_confunde_al_localizador():
    text = (
        VALID.split("[[connections]]")[0]
        + '[[connections]]\nid = "a"\nname = """\\\n  [[connections]] \\\n  port = 1"""\n'
        + 'engine = "mysql"\nhost = "h"\nport = 0\nuser = "u"\nenvironment = "develop"\n'
    )
    e = err(text)
    assert e.path == "connections[0].port"
    assert e.line == line_of(text, "port = 0")


def test_comillas_y_corchetes_en_valores():
    text = VALID.replace('name = "Dev PG"', 'name = "a]\\"[[connections]]#"').replace(
        "port = 2222", "port = 0"
    )
    e = err(text)
    assert e.path == "connections[0].tunnel.ssh.port"
    assert e.line == line_of(text, "port = 0")


def test_crlf_mantiene_lineas():
    text = VALID.replace("port = 2222", "port = 0").replace("\n", "\r\n")
    e = err(text)
    assert e.line == line_of(VALID.replace("port = 2222", "port = 0"), "port = 0")


def test_error_no_incluye_valores_sensibles_de_toml_invalido():
    e = err('x = "secreto\n')
    assert "secreto" not in str(e)
