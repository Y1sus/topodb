# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas del bloqueo de archivo de config: hilos, procesos, timeout, liberación y permisos.
import multiprocessing as mp
import os
import stat
import threading
import time

import pytest
from tdb_config import (
    LOCK_FILE,
    Config,
    ConfigError,
    add_connection,
    config_lock,
    load,
    load_policies,
    save,
    update,
    update_policies,
)
from tdb_config_samples import conn, env
from tdb_contracts import Policy

FORK = mp.get_context("fork")


def _add(path, cid):
    update(path, lambda c: add_connection(c, conn(cid)))


def _worker(path, prefix, n):
    for i in range(n):
        _add(path, f"{prefix}-{i}")


def _holder(directory, ready, release):
    with config_lock(directory):
        ready.set()
        release.wait(10)


def test_hilos_sin_perdida(tmp_path):
    path = tmp_path / "connections.toml"
    save(path, Config((env(),), ()))
    threads = [threading.Thread(target=_worker, args=(path, f"t{t}", 8)) for t in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    ids = {c.id for c in load(path).connections}
    assert ids == {f"t{t}-{i}" for t in range(4) for i in range(8)}


def test_procesos_sin_perdida(tmp_path):
    path = tmp_path / "connections.toml"
    save(path, Config((env(),), ()))
    procs = [FORK.Process(target=_worker, args=(path, f"p{p}", 6)) for p in range(3)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(20)
        assert p.exitcode == 0
    ids = {c.id for c in load(path).connections}
    assert ids == {f"p{p}-{i}" for p in range(3) for i in range(6)}
    assert not list(tmp_path.glob(".*.tmp"))


def test_policies_concurrentes_sin_perdida(tmp_path):
    path = tmp_path / "policies.toml"

    def add(name):
        update_policies(path, lambda ps: {**ps, name: Policy(name)})

    threads = [threading.Thread(target=add, args=(f"pol{i}",)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert set(load_policies(path)) == {f"pol{i}" for i in range(10)}


def test_timeout_error_legible_entre_procesos(tmp_path):
    ready, release = FORK.Event(), FORK.Event()
    proc = FORK.Process(target=_holder, args=(tmp_path, ready, release))
    proc.start()
    try:
        assert ready.wait(5)
        t0 = time.monotonic()
        with pytest.raises(ConfigError) as ei, config_lock(tmp_path, timeout=0.2):
            pass
        assert 0.15 <= time.monotonic() - t0 < 1.5
        assert "otra instancia" in str(ei.value) and LOCK_FILE in str(ei.value)
    finally:
        release.set()
        proc.join(5)
    assert proc.exitcode == 0
    with config_lock(tmp_path, timeout=1):
        pass


def test_liberado_ante_excepcion(tmp_path):
    with pytest.raises(RuntimeError), config_lock(tmp_path):
        raise RuntimeError("boom")
    ready, release = FORK.Event(), FORK.Event()
    release.set()
    proc = FORK.Process(target=_holder, args=(tmp_path, ready, release))
    proc.start()
    proc.join(5)
    assert proc.exitcode == 0 and ready.is_set()


def test_update_con_excepcion_no_toca_archivo_y_libera(tmp_path):
    path = tmp_path / "connections.toml"
    save(path, Config((env(),), (conn("a"),)))
    before = path.read_bytes()

    def boom(_):
        raise RuntimeError("x")

    with pytest.raises(RuntimeError):
        update(path, boom)
    assert path.read_bytes() == before
    with config_lock(tmp_path, timeout=0.5):
        pass


def test_reentrante_en_el_mismo_hilo(tmp_path):
    with config_lock(tmp_path, timeout=0.2), config_lock(tmp_path, timeout=0.2):
        save(tmp_path / "connections.toml", Config())
    ready, release = FORK.Event(), FORK.Event()
    release.set()
    proc = FORK.Process(target=_holder, args=(tmp_path, ready, release))
    proc.start()
    proc.join(5)
    assert proc.exitcode == 0


def test_hilo_ajeno_espera(tmp_path):
    got = []
    with config_lock(tmp_path):

        def other():
            try:
                with config_lock(tmp_path, timeout=0.1):
                    got.append("entro")
            except ConfigError:
                got.append("timeout")

        t = threading.Thread(target=other)
        t.start()
        t.join(5)
    assert got == ["timeout"]


def test_permisos_directorio_y_lock(tmp_path):
    d = tmp_path / "nuevo" / "tdb"
    save(d / "connections.toml", Config())
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / LOCK_FILE).stat().st_mode) == 0o600
    assert stat.S_IMODE((d / "connections.toml").stat().st_mode) == 0o600


def test_update_crea_directorio(tmp_path):
    path = tmp_path / "x" / "connections.toml"
    save(tmp_path / "x" / "connections.toml", Config((env(),), ()))
    cfg = update(path, lambda c: add_connection(add_connection(c, conn("a")), conn("b")))
    assert len(cfg.connections) == 2 and os.path.exists(path)


def test_el_bloqueo_crea_el_directorio_con_0700(tmp_path):
    d = tmp_path / "nuevo" / "cfg"
    with config_lock(d):
        assert d.is_dir() and (d.stat().st_mode & 0o777) == 0o700
