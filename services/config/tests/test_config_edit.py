# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de los helpers de edición: ids, duplicar, mover, carpetas, ambientes, TLS y plantillas.
import re

import pytest
from tdb_config import (
    Config,
    ConfigError,
    add_environment,
    apply_policy_template,
    clean_tls,
    duplicate_connection,
    move_connection,
    policy_templates,
    remove_environment,
    rename_folder,
    slugify_id,
    update_environment,
)
from tdb_config_samples import conn, env
from tdb_contracts import Action, Environment, Policy, Risk, Tls, TlsMode


def _cfg(*conns):
    return Config(environments=(env(),), connections=tuple(conns))


def test_slugify_normaliza_y_deduplica():
    assert slugify_id("Prod MySQL Ñandú!") == "prod-mysql-nandu"
    assert slugify_id("Dev", {"dev", "dev-2"}) == "dev-3"
    assert slugify_id("???") == "conexion"
    long = slugify_id("a" * 100, {"a" * 64})
    assert len(long) <= 64 and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", long)


def test_duplicar_sin_secret_ref_y_error_si_no_existe():
    base = conn("dev", secret_ref="tdb/dev")  # noqa: S106
    out = duplicate_connection(_cfg(base, conn("otro")), "dev", "Dev copia")
    assert [c.id for c in out.connections] == ["dev", "dev-copia", "otro"]
    assert out.connections[1].secret_ref is None and out.connections[0].secret_ref
    with pytest.raises(ConfigError, match="inexistente"):
        duplicate_connection(_cfg(base), "nada", "X")


def test_mover_normaliza_carpeta_y_error():
    out = move_connection(_cfg(conn("a")), "a", " Prod // Clientes/ ")
    assert out.connections[0].folder == "Prod/Clientes"
    with pytest.raises(ConfigError):
        move_connection(_cfg(conn("a")), "z", "X")


def test_renombrar_carpeta_con_subcarpetas():
    cfg = _cfg(conn("a", folder="Prod"), conn("b", folder="Prod/Cli"), conn("c", folder="Producto"))
    out = rename_folder(cfg, "Prod", "Live")
    assert [c.folder for c in out.connections] == ["Live", "Live/Cli", "Producto"]
    with pytest.raises(ConfigError, match="inexistente"):
        rename_folder(cfg, "Nada", "X")


def test_ambientes_alta_cambio_y_baja():
    cfg = _cfg(conn("a"))
    cfg = add_environment(cfg, Environment("prod", "#ff0000", "p"))
    cfg = update_environment(cfg, Environment("prod", "#00ff00", "p"))
    assert cfg.environments[1].color == "#00ff00"
    assert remove_environment(cfg, "prod").environments == (cfg.environments[0],)
    with pytest.raises(ConfigError, match="tiene 1 conexión"):
        remove_environment(cfg, "develop")


def test_ambiente_color_invalido_y_duplicado():
    with pytest.raises(ConfigError, match="color"):
        add_environment(_cfg(), Environment("x", "#zzz", "p"))
    with pytest.raises(ConfigError, match="duplicado"):
        add_environment(_cfg(), env())


def test_clean_tls_solo_con_disabled():
    dirty = conn("a")
    object.__setattr__(dirty, "tls", Tls(TlsMode.DISABLED, "/ca.pem", "/c.pem", "/k.pem"))
    assert clean_tls(dirty).tls == Tls()
    verify = conn("b", tls={"mode": "verify_ca", "ca_file": "/ca.pem"})
    assert clean_tls(verify) is verify


def test_plantillas():
    t = policy_templates()
    assert set(t) == {"open", "strict", "read_only"}
    assert t["strict"].action_for(Risk.DROP) is Action.BLOCK
    assert t["strict"].action_for(Risk.DELETE_WITHOUT_WHERE) is Action.BLOCK
    assert t["strict"].action_for(Risk.UPDATE_WITHOUT_WHERE) is Action.BLOCK
    assert t["strict"].action_for(Risk.DDL) is Action.CONFIRM_TYPING_NAME
    assert t["strict"].action_for(Risk.WRITE) is Action.CONFIRM
    assert t["read_only"].read_only and t["read_only"].action_for(Risk.WRITE) is Action.BLOCK
    assert not t["open"].read_only and t["open"].rules == ()


def test_aplicar_plantilla_sin_mutar_y_errores():
    pols = {"x": Policy(name="x")}
    out = apply_policy_template(pols, "prod", "strict")
    assert out["prod"].name == "prod" and out["prod"].rules == policy_templates()["strict"].rules
    assert "prod" not in pols and out["x"] is pols["x"]
    with pytest.raises(ConfigError, match="desconocida"):
        apply_policy_template(pols, "p", "nada")
    with pytest.raises(ConfigError, match="inválido"):
        apply_policy_template(pols, "Mal Nombre", "open")
