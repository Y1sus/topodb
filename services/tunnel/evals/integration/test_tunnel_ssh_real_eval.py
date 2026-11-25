# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evals de integración del túnel ssh real: bastión, jump host y passphrase por SSH_ASKPASS.
import time

import pytest

pytestmark = pytest.mark.eval

ENGINES = ["mysql", "mariadb", "postgresql"]


@pytest.mark.parametrize("engine", ENGINES)
def test_ssh_tunnel_reaches_db(engine, make_conn, open_tunnel, sql, record):
    t0 = time.monotonic()
    tunnel, events = open_tunnel(make_conn(engine))
    host, port = tunnel.endpoint
    open_s = time.monotonic() - t0
    handshake = sql.handshake(engine, host, port)
    one = sql.select1(engine, host, port)
    record.check(
        f"tunnel_ssh_{engine}",
        {"handshake": int(handshake), "select1": one, "open_seconds": round(open_s, 2)},
        {"handshake": ("==", 1), "select1": ("==", 1), "open_seconds": ("<", 10.0)},
    )
    assert host == "127.0.0.1"
    assert [e.kind.value for e in events] == ["opened"]


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_ssh_jump_host(engine, make_conn, open_tunnel, sql, record):
    tunnel, _ = open_tunnel(make_conn(engine, "jump"))
    host, port = tunnel.endpoint
    one = sql.select1(engine, host, port)
    record.check(f"tunnel_jump_{engine}", {"select1": one}, {"select1": ("==", 1)})


@pytest.mark.parametrize("engine", ["mysql", "postgresql"])
def test_passphrase_via_askpass(engine, make_conn, open_tunnel, sql, eval_env, record):
    conn = make_conn(engine, key="enc")
    with pytest.raises(Exception) as err:  # sin passphrase la llave cifrada debe fallar
        open_tunnel(conn, None)
    assert eval_env.passphrase not in str(err.value)

    tunnel, events = open_tunnel(conn, eval_env.passphrase)
    host, port = tunnel.endpoint
    one = sql.select1(engine, host, port)
    leaked = any(eval_env.passphrase in e.message for e in events)
    record.check(
        f"tunnel_passphrase_{engine}",
        {"select1": one, "passphrase_leaked": int(leaked), "fails_without_passphrase": 1},
        {
            "select1": ("==", 1),
            "passphrase_leaked": ("==", 0),
            "fails_without_passphrase": ("==", 1),
        },
    )
