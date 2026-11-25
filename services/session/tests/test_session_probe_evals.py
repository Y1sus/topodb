# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de test_connection: propiedad aleatoria de cierre, secretos y TLS, y sabotajes.
# ruff: noqa: S311, S105, S106
import random

import pytest
from probe_fakes import Rig, StrictStore, make
from tdb_session import _open, test_connection

SEED = 20261125
TLS_MODES = (None, {"mode": "required"}, {"mode": "verify_full", "ca_file": "/etc/tdb/ca.pem"})
STAGES = ("ok", "tunnel", "driver", "probe", "tls_unconfirmed", "no_proxy_secret", "empty_proxy_pw")


def _scenario(rng: random.Random) -> list[str]:
    bad: list[str] = []
    tunnel, tls, stage = (
        rng.choice(("none", "ssh", "proxy")),
        rng.choice(TLS_MODES),
        rng.choice(STAGES),
    )
    pw, proxy_pw = f"pw-{rng.getrandbits(48):x}", f"px-{rng.getrandbits(48):x}"
    rig = Rig(tls="TLSv1.3" if tls else None)
    stored = {"tdb/probe-db": pw}
    if stage != "no_proxy_secret":
        stored["tdb/probe-db-proxy"] = proxy_pw
    secrets = (pw, proxy_pw) if tunnel == "proxy" else (pw,)
    leak = RuntimeError("fallo " + " ".join(secrets))
    if stage == "tunnel":
        rig.tunnel_fail = leak
    elif stage == "driver":
        rig.driver_fail = leak
    elif stage == "probe":
        rig.driver_kw["fail"] = leak
    elif stage == "tls_unconfirmed":
        rig.driver_kw["tls"] = None
    conn = make(tunnel=tunnel, tls=tls)
    store = StrictStore(stored)
    res = test_connection(
        conn,
        secret_store=store,
        tunnel_factory=rig.tunnel_factory,
        driver_factory=rig.driver_factory,
        timeout=2,
        proxy_password="" if stage == "empty_proxy_pw" else None,
    )
    needs_tunnel = tunnel != "none"
    expect_ok = not (
        (stage == "tunnel" and needs_tunnel)
        or stage in ("driver", "probe")
        or (stage == "tls_unconfirmed" and tls)
        or (stage in ("no_proxy_secret", "empty_proxy_pw") and tunnel == "proxy")
    )
    if res.ok != expect_ok:
        bad.append(f"ok={res.ok} esperado {expect_ok} ({tunnel},{tls},{stage})")
    if not rig.all_closed:
        bad.append("quedó un recurso sin cerrar")
    if res.ok and (res.tls is None) != (tls is None):
        bad.append("tls informado no corresponde al pedido")
    if stage in ("no_proxy_secret", "empty_proxy_pw") and tunnel == "proxy" and rig.tunnels:
        bad.append("abrió túnel sin la contraseña del proxy")
    if any(s in (res.error or "") for s in secrets):
        bad.append("el error contiene un secreto")
    if res.ok and res.error is not None:
        bad.append("ok con error")
    return bad


def _all() -> list[str]:
    rng = random.Random(SEED)
    return [v for _ in range(200) for v in _scenario(rng)]


def test_propiedad_la_sonda_cierra_todo_y_no_filtra():
    assert _all() == []


SABOTAGES = {
    "no cierra recursos": (_open, "close_quietly", lambda driver, tunnel: None),
    "ignora TLS no confirmado": (_open, "check_tls_applied", lambda connection, driver: None),
    "no exige la contraseña del proxy": (_open, "check_enforced", lambda connection, pw: None),
    "no redacta errores": (_open, "describe", lambda exc, secrets: str(exc)),
}


@pytest.mark.parametrize("name", sorted(SABOTAGES))
def test_sabotaje_rompe_el_eval(monkeypatch, name):
    mod, attr, fake = SABOTAGES[name]
    monkeypatch.setattr(mod, attr, fake)
    assert _all() != []
