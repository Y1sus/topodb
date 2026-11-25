# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# ssh no queda huérfano: SIGKILL al padre, terminate y kill del grupo, con un ssh falso (sin red).
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from tdb_tunnel.ssh_tunnel import PopenProcess

SRC = Path(__file__).parents[1] / "src"
CONTRACTS = Path(__file__).parents[3] / "contracts" / "src"
DEADLINE = 6.0

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="solo POSIX")


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def wait_until(cond, timeout=DEADLINE):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def fake_ssh(tmp_path, body):
    path = tmp_path / "fake-ssh"
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o700)
    return str(path)


def read_pid(path: Path) -> int:
    assert wait_until(lambda: path.exists() and path.read_text().strip())
    return int(path.read_text())


@pytest.fixture
def cleanup():
    pids: list[int] = []
    yield pids
    for pid in pids:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


PARENT = textwrap.dedent(
    """
    import sys, time
    sys.path[:0] = [{src!r}, {contracts!r}, {tests!r}]
    from tdb_tunnel import SshTunnelProcess
    from tunnel_fakes import make_conn
    t = SshTunnelProcess(make_conn(), ssh_bin={ssh!r}, port_finder=lambda: 5000,
                         probe=lambda h, p: True)
    t.open()
    print("listo", flush=True)
    time.sleep(120)
    """
)


@pytest.mark.timeout(30)
def test_sigkill_al_padre_termina_a_ssh_en_tiempo_acotado(tmp_path, cleanup):
    pidfile = tmp_path / "ssh.pid"
    ssh = fake_ssh(tmp_path, f"echo $$ > {pidfile}\nexec sleep 120")
    code = PARENT.format(
        src=str(SRC), contracts=str(CONTRACTS), tests=str(Path(__file__).parent), ssh=ssh
    )
    parent = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        assert parent.stdout.readline().strip() == "listo", parent.stderr.read()
        ssh_pid = read_pid(pidfile)
        cleanup.append(ssh_pid)
        assert alive(ssh_pid)
        parent.send_signal(signal.SIGKILL)
        parent.wait(timeout=5)
        assert wait_until(lambda: not alive(ssh_pid)), "ssh quedó huérfano tras SIGKILL al padre"
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)


@pytest.mark.timeout(30)
def test_kill_mata_al_grupo_completo_sin_huerfanos(tmp_path, cleanup):
    pidfile = tmp_path / "ssh.pid"
    proc = PopenProcess([fake_ssh(tmp_path, f"echo $$ > {pidfile}\nexec sleep 120")], None)
    cleanup.append(proc._proc.pid)
    ssh_pid = read_pid(pidfile)
    cleanup.append(ssh_pid)
    proc.kill()
    assert proc.wait(timeout=5) < 0
    assert wait_until(lambda: not alive(ssh_pid))


@pytest.mark.timeout(30)
def test_terminate_se_propaga_y_el_codigo_de_salida_es_el_de_ssh(tmp_path, cleanup):
    pidfile = tmp_path / "ssh.pid"
    proc = PopenProcess([fake_ssh(tmp_path, f"echo $$ > {pidfile}\nexec sleep 120")], None)
    cleanup.append(proc._proc.pid)
    ssh_pid = read_pid(pidfile)
    cleanup.append(ssh_pid)
    proc.terminate()
    assert proc.wait(timeout=5) == 128 + signal.SIGTERM
    assert not alive(ssh_pid)


@pytest.mark.timeout(30)
def test_ssh_que_ignora_sigterm_muere_con_kill(tmp_path, cleanup):
    pidfile = tmp_path / "ssh.pid"
    body = f"trap '' TERM\necho $$ > {pidfile}\nwhile :; do sleep 1; done"
    proc = PopenProcess([fake_ssh(tmp_path, body)], None)
    cleanup.append(proc._proc.pid)
    ssh_pid = read_pid(pidfile)
    cleanup.append(ssh_pid)
    proc.terminate()
    with pytest.raises(subprocess.TimeoutExpired):
        proc.wait(timeout=0.5)
    proc.kill()
    proc.wait(timeout=5)
    assert wait_until(lambda: not alive(ssh_pid))


@pytest.mark.timeout(30)
def test_codigo_de_salida_y_stderr_de_ssh_se_conservan(tmp_path):
    proc = PopenProcess([fake_ssh(tmp_path, "echo 'boom' >&2; exit 255")], None)
    assert proc.wait(timeout=5) == 255
    assert "boom" in proc.stderr_text()


def test_ejecutable_inexistente_sigue_siendo_file_not_found(tmp_path):
    with pytest.raises(FileNotFoundError):
        PopenProcess([str(tmp_path / "nope")], None)


@pytest.mark.timeout(30)
def test_la_tuberia_del_guardian_se_cierra_al_terminar(tmp_path):
    proc = PopenProcess([fake_ssh(tmp_path, "exit 0")], None)
    assert proc.wait(timeout=5) == 0
    assert proc._alive_fd == -1


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG es solo Linux")
@pytest.mark.timeout(30)
def test_linux_sigkill_al_guardian_tambien_mata_a_ssh(tmp_path, cleanup):
    pidfile = tmp_path / "ssh.pid"
    proc = PopenProcess([fake_ssh(tmp_path, f"echo $$ > {pidfile}\nexec sleep 120")], None)
    cleanup.append(proc._proc.pid)
    ssh_pid = read_pid(pidfile)
    cleanup.append(ssh_pid)
    os.kill(proc._proc.pid, signal.SIGKILL)
    proc.wait(timeout=5)
    assert wait_until(lambda: not alive(ssh_pid)), "ssh sobrevivió al guardián"


@pytest.mark.timeout(30)
def test_sigkill_al_padre_tambien_mata_a_los_descendientes_de_ssh(tmp_path, cleanup):
    sshpid, childpid = tmp_path / "ssh.pid", tmp_path / "child.pid"
    ssh = fake_ssh(tmp_path, f"echo $$ > {sshpid}\nsleep 120 &\necho $! > {childpid}\nwait")
    code = PARENT.format(
        src=str(SRC), contracts=str(CONTRACTS), tests=str(Path(__file__).parent), ssh=ssh
    )
    parent = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        assert parent.stdout.readline().strip() == "listo", parent.stderr.read()
        pids = [read_pid(sshpid), read_pid(childpid)]
        cleanup.extend(pids)
        parent.send_signal(signal.SIGKILL)
        parent.wait(timeout=5)
        assert wait_until(lambda: not any(alive(p) for p in pids)), "quedaron descendientes"
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)


@pytest.mark.timeout(30)
def test_poll_ve_la_muerte_de_ssh_al_instante_no_tras_un_tick_del_guardian(tmp_path):
    """Regresión: con un guardián que sondea cada 0,2 s, is_alive() daba un endpoint muerto."""
    stamp = tmp_path / "exit.ns"
    ssh = fake_ssh(tmp_path, f"sleep 0.07\ndate +%s%N > {stamp}\nexit 0")
    worst = 0.0
    for _ in range(10):
        proc = PopenProcess([ssh], None)
        end = time.monotonic() + DEADLINE
        while proc.poll() is None and time.monotonic() < end:
            time.sleep(0.001)
        lag = time.time() - int(stamp.read_text()) / 1e9
        worst = max(worst, lag)
        assert proc.poll() == 0
    assert worst < 0.1, f"el guardián tardó {worst:.3f} s en reflejar la salida de ssh"
