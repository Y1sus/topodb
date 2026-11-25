# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Ciclo de vida del túnel ssh con spawn, reloj y probe falsos.
import pytest
from tdb_tunnel import (
    EventKind,
    SshTunnelProcess,
    TunnelError,
    TunnelNotNeeded,
    TunnelState,
)
from tunnel_fakes import PASSPHRASE, FakeClock, FakeProc, Spawner, make_conn


def build(spawner, probe=lambda h, p: True, clock=None, events=None, ports=None, **kw):
    clock = clock or FakeClock()
    ports = iter(ports or range(5000, 5100))
    return SshTunnelProcess(
        make_conn(user="u"),
        kw.pop("passphrase", None),
        spawn=spawner,
        port_finder=lambda: next(ports),
        probe=probe,
        sleep=clock.sleep,
        clock=clock,
        on_event=events.append if events is not None else None,
        **kw,
    )


def test_abre_y_expone_endpoint():
    ev = []
    t = build(Spawner(FakeProc()), events=ev)
    assert t.open() == ("127.0.0.1", 5000)
    assert t.endpoint == ("127.0.0.1", 5000)
    assert t.state is TunnelState.OPEN and t.is_alive()
    assert [e.kind for e in ev] == [EventKind.OPENED]


def test_open_idempotente_si_vivo():
    sp = Spawner(FakeProc())
    t = build(sp)
    t.open()
    t.open()
    assert len(sp.calls) == 1


def test_endpoint_sin_abrir():
    with pytest.raises(TunnelError):
        build(Spawner()).endpoint  # noqa: B018


def test_espera_hasta_que_el_probe_responde():
    answers = iter([False, False, True])
    clock = FakeClock()
    t = build(Spawner(FakeProc()), probe=lambda h, p: next(answers), clock=clock)
    t.open()
    assert clock.sleeps == [0.1, 0.1]


def test_proceso_muere_pronto_con_stderr_redactado(tmp_path):
    msg = f"Permission denied {PASSPHRASE} (publickey)."
    t = build(
        Spawner(FakeProc(stderr=msg, dies_after_polls=0)),
        probe=lambda h, p: False,
        passphrase=PASSPHRASE,
        helper_dir=tmp_path,
    )
    with pytest.raises(TunnelError) as err:
        t.open()
    assert "Permission denied" in str(err.value)
    assert PASSPHRASE not in str(err.value)
    assert t.state is TunnelState.DOWN


def test_stderr_limitado():
    t = build(Spawner(FakeProc(stderr="e" * 9000, dies_after_polls=0)), probe=lambda h, p: False)
    with pytest.raises(TunnelError) as err:
        t.open()
    assert len(str(err.value)) < 700


def test_nunca_queda_listo_timeout_y_mata():
    proc = FakeProc()
    clock = FakeClock()
    t = build(Spawner(proc), probe=lambda h, p: False, clock=clock, ready_timeout=1.0)
    with pytest.raises(TunnelError, match="no quedó listo"):
        t.open()
    assert proc.killed
    assert clock.now >= 1.0


def test_muere_justo_despues_del_probe_no_cuenta_como_listo():
    t = build(Spawner(FakeProc(dies_after_polls=1, stderr="boom")))
    with pytest.raises(TunnelError, match="boom"):
        t.open()


def test_close_termina_bien():
    proc = FakeProc()
    t = build(Spawner(proc))
    t.open()
    t.close()
    assert proc.terminated and not proc.killed
    assert t.state is TunnelState.CLOSED and not t.is_alive()


def test_close_hace_kill_si_ignora_terminate():
    proc = FakeProc(ignores_terminate=True)
    t = build(Spawner(proc))
    t.open()
    t.close()
    assert proc.terminated and proc.killed


def test_close_idempotente_y_un_solo_evento():
    ev = []
    t = build(Spawner(FakeProc()), events=ev)
    t.open()
    t.close()
    t.close()
    assert [e.kind for e in ev] == [EventKind.OPENED, EventKind.CLOSED]


def test_close_sin_abrir():
    t = build(Spawner())
    t.close()
    assert t.state is TunnelState.CLOSED


def test_context_manager_borra_helper(tmp_path):
    with build(Spawner(FakeProc()), passphrase=PASSPHRASE, helper_dir=tmp_path) as t:
        assert list(tmp_path.glob("*/askpass.sh"))
        assert t.is_alive()
    assert not list(tmp_path.iterdir())


def test_helper_se_borra_si_falla_la_apertura(tmp_path):
    t = build(
        Spawner(FakeProc(dies_after_polls=0)),
        probe=lambda h, p: False,
        passphrase=PASSPHRASE,
        helper_dir=tmp_path,
    )
    with pytest.raises(TunnelError):
        t.open()
    assert not list(tmp_path.iterdir())


def test_caida_detectada_emite_down_una_vez():
    ev = []
    proc = FakeProc()
    t = build(Spawner(proc), events=ev)
    t.open()
    proc.rc = 255
    assert not t.is_alive()
    assert not t.is_alive()
    assert [e.kind for e in ev] == [EventKind.OPENED, EventKind.DOWN]
    assert t.state is TunnelState.DOWN


def test_reabrir_tras_caida_usa_nuevo_proceso():
    p1, p2 = FakeProc(), FakeProc()
    t = build(Spawner(p1, p2))
    t.open()
    p1.rc = 1
    assert t.open() == ("127.0.0.1", 5001)


def test_puerto_ocupado_reintenta_con_otro_puerto():
    busy = FakeProc(stderr="bind [127.0.0.1]:5000: Address already in use", dies_after_polls=0)
    sp = Spawner(busy, FakeProc())
    t = build(sp, probe=lambda h, p: p == 5001)
    assert t.open() == ("127.0.0.1", 5001)
    assert len(sp.calls) == 2
    assert "127.0.0.1:5001:db.internal:3306" in sp.calls[1][0]


def test_puerto_ocupado_agota_intentos():
    procs = [FakeProc(stderr="Address already in use", dies_after_polls=0) for _ in range(3)]
    t = build(Spawner(*procs), probe=lambda h, p: False, max_port_attempts=3)
    with pytest.raises(TunnelError, match="sin puerto local libre tras 3"):
        t.open()


def test_error_que_no_es_de_puerto_no_reintenta():
    sp = Spawner(FakeProc(stderr="Permission denied", dies_after_polls=0), FakeProc())
    t = build(sp, probe=lambda h, p: False)
    with pytest.raises(TunnelError):
        t.open()
    assert len(sp.calls) == 1


def test_ssh_no_encontrado():
    def spawn(argv, env):
        raise FileNotFoundError

    t = build(spawn)
    with pytest.raises(TunnelError, match="no se encontró"):
        t.open()


def test_evento_failed_en_apertura_fallida():
    ev = []
    t = build(
        Spawner(FakeProc(stderr="x", dies_after_polls=0)), probe=lambda h, p: False, events=ev
    )
    with pytest.raises(TunnelError):
        t.open()
    assert [e.kind for e in ev] == [EventKind.FAILED]


def test_callback_roto_no_tumba_el_tunel():
    def boom(e):
        raise RuntimeError

    t = build(Spawner(FakeProc()))
    t._on_event = boom
    t.open()
    assert t.is_alive()


def test_kind_none_y_proxy_rechazados():
    with pytest.raises(TunnelNotNeeded):
        SshTunnelProcess(make_conn("none"))
    with pytest.raises(TunnelError):
        SshTunnelProcess(make_conn("proxy"))


def _script(tmp_path, body):
    path = tmp_path / "fake-ssh"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
    return str(path)


def test_popen_real_con_ssh_falso_muere_con_stderr(tmp_path):
    t = SshTunnelProcess(
        make_conn(),
        ssh_bin=_script(tmp_path, "echo 'Permission denied (publickey).' >&2; exit 255"),
        port_finder=lambda: 5000,
        probe=lambda h, p: False,
        ready_timeout=1.5,
        poll_interval=0.01,
    )
    with pytest.raises(TunnelError, match="Permission denied"):
        t.open()


def test_popen_real_con_ssh_falso_vivo_y_close_termina(tmp_path):
    t = SshTunnelProcess(
        make_conn(),
        ssh_bin=_script(tmp_path, "exec sleep 30"),
        port_finder=lambda: 5000,
        probe=lambda h, p: True,
        terminate_timeout=1.0,
    )
    t.open()
    proc = t._proc
    assert proc is not None and proc.poll() is None
    t.close()
    assert proc.poll() is not None


def test_popen_ssh_inexistente(tmp_path):
    t = SshTunnelProcess(make_conn(), ssh_bin=str(tmp_path / "nope"), port_finder=lambda: 5000)
    with pytest.raises(TunnelError, match="no se encontró"):
        t.open()


def _jump_tunnel(tmp_path, spawner, **kw):
    return SshTunnelProcess(
        make_conn(user="u", jump="hopa,v@[2001:db8::2]:2200", identity_file="~/.ssh/k"),
        spawn=spawner,
        port_finder=lambda: 5000,
        probe=lambda h, p: True,
        helper_dir=tmp_path,
        **kw,
    )


def test_jump_escribe_config_antes_del_spawn_y_la_borra_al_cerrar(tmp_path):
    seen = {}

    def spawn(argv, env):
        cfg = argv[argv.index("-F") + 1]
        seen["argv"] = list(argv)
        seen["text"] = open(cfg, encoding="utf-8").read()
        seen["cfg"] = cfg
        return FakeProc()

    t = _jump_tunnel(tmp_path, spawn)
    t.open()
    assert seen["argv"][seen["argv"].index("-J") + 1] == "tdb-j0,tdb-j1"
    assert "HostName 2001:db8::2" in seen["text"] and 'IdentityFile "~/.ssh/k"' in seen["text"]
    assert not any("hopa" in a or "2200" in a for a in seen["argv"])
    assert list(tmp_path.iterdir())
    t.close()
    assert not list(tmp_path.iterdir())


def test_jump_borra_config_si_la_apertura_falla(tmp_path):
    t = _jump_tunnel(tmp_path, Spawner(FakeProc(stderr="Permission denied", dies_after_polls=0)))
    with pytest.raises(TunnelError):
        t.open()
    assert not list(tmp_path.iterdir())


def test_sin_jump_no_se_crea_config(tmp_path):
    sp = Spawner(FakeProc())
    build(sp, helper_dir=tmp_path).open()
    assert not list(tmp_path.iterdir())
    assert "-F" not in sp.calls[0][0]


def test_jump_con_directorio_de_config_inseguro_no_lanza_nada_ni_deja_archivos(tmp_path):
    bad = tmp_path / "con espacio"
    bad.mkdir()
    sp = Spawner(FakeProc())
    t = _jump_tunnel(bad, sp)
    with pytest.raises(TunnelError, match="no seguros"):
        t.open()
    assert sp.calls == []
    assert not list(bad.iterdir())
