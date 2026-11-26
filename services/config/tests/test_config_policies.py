# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de lectura, errores con línea y escritura de policies.toml.
import stat

import pytest
from tdb_config import (
    LOCK_FILE,
    ConfigError,
    dumps_policies,
    load_policies,
    loads_policies,
    policies_path,
    save_policies,
)
from tdb_contracts import RULE_KEYS, SCHEMA_VERSION, Action, Policy, Risk

TEXT = f"""\
schema_version = {SCHEMA_VERSION}

[policies.relaxed]
read_only = false
ddl = "confirm"

[policies.strict]
read_only = true
delete_without_where = "block"
update_without_where = "block"
drop = "confirm_typing_name"
ddl = "confirm_typing_name"
unclassified = "block"
"""


def err(text: str) -> ConfigError:
    with pytest.raises(ConfigError) as info:
        loads_policies(text)
    return info.value


def line_of(text: str, needle: str) -> int:
    return next(i for i, ln in enumerate(text.split("\n"), 1) if ln == needle)


def test_lee_politicas():
    pols = loads_policies(TEXT)
    assert list(pols) == ["relaxed", "strict"]
    assert pols["relaxed"].action_for(Risk.DDL) is Action.CONFIRM
    assert pols["relaxed"].action_for(Risk.DROP) is None
    strict = pols["strict"]
    assert strict.name == "strict" and strict.read_only
    assert strict.action_for(Risk.DELETE_WITHOUT_WHERE) is Action.BLOCK
    assert strict.action_for(Risk.DDL) is Action.CONFIRM_TYPING_NAME


def test_cada_clave_de_riesgo_es_aceptada():
    body = "\n".join(f'{k} = "confirm"' for k in RULE_KEYS)
    pols = loads_policies(f"[policies.todo]\n{body}\n")
    assert len(pols["todo"].rules) == len(Risk)


def test_sin_version_se_asume_actual():
    assert loads_policies("[policies.a]\nread_only = true\n")["a"].read_only


def test_vacio_y_solo_encabezado():
    assert loads_policies("") == {}
    assert loads_policies("schema_version = 3\n") == {}


def test_inexistente_es_vacio(tmp_path):
    assert load_policies(tmp_path / "policies.toml") == {}


def test_typo_de_regla_con_linea_exacta():
    text = TEXT.replace("delete_without_where", "delete_whitout_where")
    e = err(text)
    assert e.path == "policies.strict.delete_whitout_where"
    assert e.line == line_of(text, 'delete_whitout_where = "block"')
    assert e.message == "campo desconocido"
    assert str(e).startswith(f"policies.toml:{e.line}: policies.strict.delete_whitout_where: ")


def test_accion_desconocida_con_linea_exacta():
    text = TEXT.replace('drop = "confirm_typing_name"', 'drop = "nuke"')
    e = err(text)
    assert e.path == "policies.strict.drop"
    assert e.line == line_of(text, 'drop = "nuke"')
    assert "valor inválido" in e.message


@pytest.mark.parametrize("value", ["5", "true", "['block']"])
def test_accion_no_texto(value):
    text = TEXT.replace('ddl = "confirm"', f"ddl = {value}")
    e = err(text)
    assert (e.path, e.line) == ("policies.relaxed.ddl", line_of(text, f"ddl = {value}"))


def test_read_only_no_booleano():
    text = TEXT.replace("read_only = true", 'read_only = "si"')
    e = err(text)
    assert (e.path, e.line) == ("policies.strict.read_only", line_of(text, 'read_only = "si"'))


def test_version_futura():
    e = err("# c\nschema_version = 8\n" + TEXT.split("\n", 1)[1])
    assert (e.path, e.line) == ("schema_version", 2)
    assert "más nueva" in e.message


@pytest.mark.parametrize("version", ["2", "1"])
def test_version_antigua_no_existe(version):
    e = err(TEXT.replace(f"schema_version = {SCHEMA_VERSION}", f"schema_version = {version}"))
    assert e.path == "schema_version" and e.line == 1


def test_version_no_entera():
    assert err('schema_version = "3"\n').path == "schema_version"


@pytest.mark.parametrize("name", ["Bad Name", "UPPER", "a.b", "-x", "con]"])
def test_nombre_invalido(name):
    text = f'schema_version = 3\n\n[policies."{name}"]\nread_only = true\n'
    e = err(text)
    assert e.line == 3
    assert e.path == f"policies.{name}"


def test_tabla_no_tabla():
    text = 'schema_version = 3\n\n[policies]\nstrict = "block"\n'
    e = err(text)
    assert (e.path, e.line) == ("policies.strict", 4)


def test_policies_no_tabla():
    e = err("schema_version = 3\npolicies = 5\n")
    assert (e.path, e.line) == ("policies", 2)


def test_name_dentro_de_la_tabla_se_rechaza():
    text = TEXT.replace("read_only = true", 'read_only = true\nname = "otro"')
    e = err(text)
    assert (e.path, e.line) == ("policies.strict.name", line_of(text, 'name = "otro"'))


def test_schema_version_dentro_de_la_tabla_se_rechaza():
    text = TEXT.replace("read_only = true", "read_only = true\nschema_version = 3")
    assert err(text).path == "policies.strict.schema_version"


def test_clave_raiz_desconocida():
    e = err(
        TEXT.replace(
            f"schema_version = {SCHEMA_VERSION}\n",
            f"schema_version = {SCHEMA_VERSION}\nextra = 1\n",
        )
    )
    assert (e.path, e.line) == ("extra", 2)


def test_password_en_politica_se_rechaza():
    text = TEXT.replace("read_only = true", 'read_only = true\npassword = "x"')
    assert err(text).path == "policies.strict.password"


def test_sintaxis_invalida_con_linea():
    e = err('schema_version = 3\n[policies.a]\nddl = "sin cerrar\n')
    assert e.line == 3 and e.path == ""


def test_tabla_duplicada_es_error_de_sintaxis():
    e = err("[policies.a]\n[policies.a]\n")
    assert e.line == 2


def test_politica_vacia_es_valida():
    pols = loads_policies("[policies.nada]\n")
    assert pols["nada"] == Policy(name="nada")


def test_ida_y_vuelta_exacta_del_archivo(tmp_path):
    p = policies_path(tmp_path)
    save_policies(p, loads_policies(TEXT))
    first = p.read_text()
    assert load_policies(p) == loads_policies(TEXT)
    save_policies(p, load_policies(p))
    assert p.read_text() == first


def test_dumps_estable_y_con_version():
    pols = loads_policies(TEXT)
    out = dumps_policies(pols)
    assert out.startswith(f"schema_version = {SCHEMA_VERSION}\n")
    assert "name = " not in out
    assert dumps_policies(loads_policies(out)) == out


def test_vacio_se_guarda_solo_con_version(tmp_path):
    p = tmp_path / "policies.toml"
    save_policies(p, {})
    assert p.read_text() == f"schema_version = {SCHEMA_VERSION}\n"


def test_guardado_permisos_y_sin_temporales(tmp_path):
    p = tmp_path / "a" / "tdb" / "policies.toml"
    save_policies(p, loads_policies(TEXT))
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert [x.name for x in p.parent.iterdir() if x.name != LOCK_FILE] == ["policies.toml"]


def test_permisos_se_corrigen_en_archivo_existente(tmp_path):
    p = tmp_path / "policies.toml"
    p.write_text("")
    p.chmod(0o644)
    save_policies(p, loads_policies(TEXT))
    assert stat.S_IMODE(p.stat().st_mode) == 0o600


def test_guardar_invalida_no_toca_el_original(tmp_path):
    p = tmp_path / "policies.toml"
    save_policies(p, loads_policies(TEXT))
    before = p.read_text()
    with pytest.raises(ConfigError):
        save_policies(p, {"ok": Policy(name="Mal Nombre")})
    assert p.read_text() == before
    assert [x.name for x in tmp_path.iterdir() if x.name != LOCK_FILE] == ["policies.toml"]


def test_guardar_clave_distinta_del_nombre():
    with pytest.raises(ConfigError, match="no coincide"):
        dumps_policies({"a": Policy(name="b")})


def test_guardar_regla_duplicada():
    pol = Policy(name="a", rules=((Risk.DDL, Action.ALLOW), (Risk.DDL, Action.BLOCK)))
    with pytest.raises(ConfigError, match="duplicada"):
        dumps_policies({"a": pol})


def test_reglas_se_normalizan_al_orden_de_risk():
    pol = Policy(
        name="a",
        rules=(
            (Risk.UNCLASSIFIED, Action.BLOCK),
            (Risk.DDL, Action.ALLOW),
            (Risk.DROP, Action.BLOCK),
        ),
    )
    out = dumps_policies({"a": pol})
    assert out.index("drop") < out.index("ddl") < out.index("unclassified")
    back = loads_policies(out)["a"]
    assert back.rules == (
        (Risk.DROP, Action.BLOCK),
        (Risk.DDL, Action.ALLOW),
        (Risk.UNCLASSIFIED, Action.BLOCK),
    )
    assert dumps_policies(loads_policies(out)) == out


@pytest.mark.parametrize("version", [3, SCHEMA_VERSION])
def test_versiones_3_a_vigente_se_aceptan_sin_migrar(version):
    text = f"schema_version = {version}\n[policies.a]\nread_only = true\n"
    assert loads_policies(text)["a"].read_only


def test_version_mayor_a_la_vigente_falla():
    e = err(f"schema_version = {SCHEMA_VERSION + 1}\n")
    assert (e.path, e.line) == ("schema_version", 1)
    assert "más nueva" in e.message


def test_archivo_no_utf8(tmp_path):
    p = tmp_path / "policies.toml"
    p.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError, match="UTF-8"):
        load_policies(p)


def test_ruta_por_defecto(tmp_path):
    assert policies_path(tmp_path) == tmp_path / "policies.toml"
