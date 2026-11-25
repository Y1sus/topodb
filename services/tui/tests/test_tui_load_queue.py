# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de LoadQueue: una carga a la vez por conexión, SessionBusy se reintenta, no se falla.
from __future__ import annotations

import random

from tdb_session.api import SessionBusy
from tdb_tui.load_queue import LoadQueue


class Sim:
    """Simula workers: `spawn` encola trabajos y `step` completa uno elegido al azar."""

    def __init__(self, seed: int, busy_rate: float = 0.3) -> None:
        self.rng = random.Random(seed)  # noqa: S311
        self.jobs: list = []
        self.timers: list = []
        self.active = 0
        self.max_active = 0
        self.busy_rate = busy_rate
        self.done: list = []
        self.errors: list = []

    def spawn(self, fn, ok, err) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.jobs.append((fn, ok, err))

    def later(self, delay, cb) -> None:
        self.timers.append(cb)

    def step(self) -> bool:
        if self.jobs:
            fn, ok, err = self.jobs.pop(self.rng.randrange(len(self.jobs)))
            self.active -= 1
            if self.rng.random() < self.busy_rate:
                err(SessionBusy("ocupada"))
            else:
                ok(fn())
            return True
        if self.timers:
            self.timers.pop(0)()
            return True
        return False


def drain(sim: Sim, limit: int = 10000) -> None:
    for _ in range(limit):
        if not sim.step():
            return
    raise AssertionError("la simulación no termina")


def test_nunca_hay_dos_cargas_a_la_vez_por_conexion_y_todas_terminan():
    for seed in range(60):
        sim = Sim(seed)
        q = LoadQueue(sim.spawn, sim.later, max_retries=10_000)
        rng = random.Random(seed)  # noqa: S311
        n = rng.randint(1, 25)
        for i in range(n):
            q.submit("c", ("k", i), lambda i=i: i, sim.done.append, sim.errors.append)
            if rng.random() < 0.4:
                sim.step()
        drain(sim)
        assert sim.max_active == 1
        assert sorted(sim.done) == list(range(n)) and sim.errors == []
        assert q.idle("c")


def test_conexiones_distintas_corren_en_paralelo_pero_cada_una_en_serie():
    sim = Sim(1, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later)
    for conn in ("a", "b"):
        for i in range(3):
            q.submit(conn, i, lambda: 0, lambda _: None, lambda _: None)
    assert sim.max_active == 2 and len(sim.jobs) == 2
    drain(sim)


def test_session_busy_se_reintenta_y_no_se_reporta_como_fallo():
    sim = Sim(0, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later, max_retries=3)
    q.submit("c", "k", lambda: "ok", sim.done.append, sim.errors.append)
    fn, ok, err = sim.jobs.pop()
    err(SessionBusy("x"))
    assert sim.errors == [] and q.retries == 1 and not q.idle("c")
    sim.timers.pop()()
    assert len(sim.jobs) == 1
    fn2, ok2, _ = sim.jobs.pop()
    ok2(fn2())
    assert sim.done == ["ok"] and q.idle("c")


def test_tras_agotar_reintentos_se_informa_el_error_una_sola_vez():
    sim = Sim(0, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later, max_retries=2)
    q.submit("c", "k", lambda: 1, sim.done.append, sim.errors.append)
    for _ in range(3):
        _, _, err = sim.jobs.pop()
        err(SessionBusy("x"))
        if sim.timers:
            sim.timers.pop()()
    assert len(sim.errors) == 1 and isinstance(sim.errors[0], SessionBusy)
    assert q.idle("c") and sim.done == []


def test_otros_errores_no_se_reintentan():
    sim = Sim(0, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later)
    q.submit("c", "k", lambda: 1, sim.done.append, sim.errors.append)
    _, _, err = sim.jobs.pop()
    err(RuntimeError("boom"))
    assert q.retries == 0 and len(sim.errors) == 1 and q.idle("c")


def test_claves_repetidas_pendientes_se_ignoran():
    sim = Sim(0, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later)
    assert q.submit("c", "k", lambda: 1, sim.done.append, sim.errors.append)
    assert not q.submit("c", "k", lambda: 2, sim.done.append, sim.errors.append)
    drain(sim)
    assert sim.done == [1]
    assert q.submit("c", "k", lambda: 3, sim.done.append, sim.errors.append)


def test_invalidar_descarta_pendientes_y_resultados_en_vuelo():
    sim = Sim(0, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later)
    q.submit("c", 1, lambda: 1, sim.done.append, sim.errors.append)
    q.submit("c", 2, lambda: 2, sim.done.append, sim.errors.append)
    fn, ok, _ = sim.jobs.pop()
    q.invalidate("c")
    ok(fn())  # resultado viejo: se ignora
    assert sim.done == [] and q.idle("c")
    drain(sim)
    assert sim.done == []


def test_wait_idle_es_acotado():
    sim = Sim(0, busy_rate=0)
    q = LoadQueue(sim.spawn, sim.later)
    assert q.wait_idle("c", 0.01)
    q.submit("c", "k", lambda: 1, lambda _: None, lambda _: None)
    assert not q.wait_idle("c", 0.01)


# ------------------------------------------------------------------ sabotaje


class Saboteada(LoadQueue):
    """Ignora `inflight`: lanza todo de inmediato, como un cargador sin serializar."""

    def _pump(self, conn_id: str) -> None:
        lane = self._lane(conn_id)
        while lane.queue:
            lane.inflight = False
            super()._pump(conn_id)


def test_sabotaje_un_cargador_concurrente_rompe_la_propiedad():
    sim = Sim(3, busy_rate=0)
    q = Saboteada(sim.spawn, sim.later)
    for i in range(5):
        q.submit("c", i, lambda: 0, lambda _: None, lambda _: None)
    assert sim.max_active > 1  # la propiedad de arriba (== 1) lo detectaría
