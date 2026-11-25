# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del supervisor: reconexión con backoff, agotamiento y cierre.
# ruff: noqa: S311
import random

import pytest
from tdb_tunnel import (
    EventKind,
    SshTunnelProcess,
    Supervisor,
    TunnelClosed,
    TunnelError,
    TunnelState,
    backoff,
)
from tunnel_fakes import FakeClock, FakeProc, Spawner, make_conn


class Flaky:
    """Túnel falso: open() falla n veces y luego abre."""

    connection_id = "demo"

    def __init__(self, fail_times):
        self.fail_times = fail_times
        self.opens = 0
        self.state = TunnelState.DOWN
        self.alive = False
        self.on_open = None

    def is_alive(self):
        return self.alive

    @property
    def endpoint(self):
        return ("127.0.0.1", 7000)

    def open(self):
        self.opens += 1
        if self.on_open:
            self.on_open()
        if self.opens <= self.fail_times:
            raise TunnelError(f"fallo {self.opens}")
        self.alive = True
        self.state = TunnelState.OPEN
        return self.endpoint

    def close(self):
        self.state = TunnelState.CLOSED


def sup(tunnel, **kw):
    clock = FakeClock()
    ev = []
    s = Supervisor(
        tunnel,
        sleep=clock.sleep,
        delays=lambda: backoff(1, 2, 8, 0, random.Random(0)),
        on_event=ev.append,
        **kw,
    )
    return s, clock, ev


def test_vivo_no_hace_nada():
    t = Flaky(0)
    t.alive = True
    s, clock, ev = sup(t)
    assert s.ensure_alive() == ("127.0.0.1", 7000)
    assert t.opens == 0 and not clock.sleeps and not ev


def test_reabre_con_backoff_creciente():
    t = Flaky(2)
    s, clock, ev = sup(t)
    assert s.ensure_alive() == ("127.0.0.1", 7000)
    assert clock.sleeps == [1, 2, 4]
    assert [e.kind for e in ev] == [EventKind.RETRYING] * 3
    assert [e.attempt for e in ev] == [1, 2, 3]
    assert ev[1].message == "fallo 1" and ev[1].delay == 2


def test_agotado_lanza_error_claro_y_evento():
    t = Flaky(99)
    s, clock, ev = sup(t, max_attempts=3)
    with pytest.raises(TunnelError, match="reconexión agotada tras 3 intentos: fallo 3"):
        s.ensure_alive()
    assert t.opens == 3
    assert ev[-1].kind is EventKind.FAILED


def test_cerrado_no_se_reabre():
    t = Flaky(0)
    t.state = TunnelState.CLOSED
    s, _, _ = sup(t)
    with pytest.raises(TunnelClosed):
        s.ensure_alive()
    assert t.opens == 0


def test_cierre_durante_la_espera():
    t = Flaky(0)
    s = Supervisor(
        t, sleep=lambda d: setattr(t, "state", TunnelState.CLOSED), delays=lambda: backoff(jitter=0)
    )
    with pytest.raises(TunnelClosed):
        s.ensure_alive()
    assert t.opens == 0


def test_watch_corta_con_stop():
    t = Flaky(0)
    t.alive = True
    s, _, _ = sup(t)
    calls = iter([False, False, True])
    naps = []
    s.watch(lambda: next(calls), 2.0, sleep=naps.append)
    assert naps == [2.0, 2.0]


def test_integracion_con_ssh_real_falso():
    p1, p2 = FakeProc(), FakeProc()
    clock = FakeClock()
    ports = iter(range(5000, 5100))
    tun = SshTunnelProcess(
        make_conn(),
        spawn=Spawner(p1, p2),
        port_finder=lambda: next(ports),
        probe=lambda h, p: True,
        sleep=clock.sleep,
        clock=clock,
    )
    s = Supervisor(tun, sleep=clock.sleep, delays=lambda: backoff(jitter=0))
    assert s.ensure_alive() == ("127.0.0.1", 5000)
    p1.rc = 255
    assert s.ensure_alive() == ("127.0.0.1", 5001)
    tun.close()
    with pytest.raises(TunnelClosed):
        s.ensure_alive()
