# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Túnel ssh -L como subproceso: apertura con readiness, cierre limpio y estado.
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Protocol, Self

from tdb_contracts import Connection, TunnelKind

from tdb_tunnel import askpass, jumpconf
from tdb_tunnel.base import Endpoint
from tdb_tunnel.command import LOCAL_ADDR, build_ssh_command
from tdb_tunnel.errors import TunnelError, TunnelNotNeeded
from tdb_tunnel.events import EventCallback, EventKind, TunnelEvent, TunnelState, emit
from tdb_tunnel.ports import find_free_port, port_busy, tcp_probe
from tdb_tunnel.redact import redact


class ProcessLike(Protocol):
    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...
    def stderr_text(self) -> str: ...


GUARD = Path(__file__).with_name("guard.py")


class PopenProcess:
    """ssh bajo un guardián, con stderr a un archivo anónimo y sesión propia.

    El guardián (`guard.py`) lee el extremo de lectura de una tubería cuyo extremo de escritura
    solo tiene tdb: si tdb muere (incluso con SIGKILL) el kernel cierra la tubería y el guardián
    mata a ssh. terminate/kill se envían al grupo de procesos para no dejar ssh huérfano.
    """

    def __init__(self, argv: Sequence[str], env: Mapping[str, str] | None) -> None:
        if shutil.which(argv[0]) is None:
            raise FileNotFoundError(argv[0])
        self._err: IO[bytes] = tempfile.TemporaryFile()  # noqa: SIM115
        read_fd, self._alive_fd = os.pipe()
        try:
            self._proc = subprocess.Popen(  # noqa: S603
                [sys.executable, "-I", "-S", str(GUARD), str(read_fd), "--", *argv],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=self._err,
                env=None if env is None else dict(env),
                start_new_session=True,
                pass_fds=(read_fd,),
            )
        except BaseException:
            self._err.close()
            os.close(self._alive_fd)
            raise
        finally:
            os.close(read_fd)

    def _release(self) -> None:
        if self._alive_fd >= 0 and self._proc.returncode is not None:
            fd, self._alive_fd = self._alive_fd, -1
            os.close(fd)

    def __del__(self) -> None:
        fd, self._alive_fd = getattr(self, "_alive_fd", -1), -1
        if fd >= 0:
            os.close(fd)

    def _signal_group(self, sig: signal.Signals) -> None:
        if self._proc.returncode is not None:
            return
        try:
            os.killpg(self._proc.pid, sig)
        except ProcessLookupError:
            pass

    def poll(self) -> int | None:
        rc = self._proc.poll()
        self._release()
        return rc

    def terminate(self) -> None:
        self._signal_group(signal.SIGTERM)

    def kill(self) -> None:
        self._signal_group(signal.SIGKILL)

    def wait(self, timeout: float | None = None) -> int:
        rc = self._proc.wait(timeout)
        self._release()
        return rc

    def stderr_text(self) -> str:
        try:
            self._err.seek(0, 2)
            size = self._err.tell()
            self._err.seek(max(0, size - 4096))
            return self._err.read().decode("utf-8", "replace")
        except (OSError, ValueError):
            return ""


Spawn = Callable[[Sequence[str], Mapping[str, str] | None], ProcessLike]


def popen_spawn(argv: Sequence[str], env: Mapping[str, str] | None) -> ProcessLike:
    return PopenProcess(argv, env)


class SshTunnelProcess:
    def __init__(
        self,
        conn: Connection,
        passphrase: str | None = None,
        *,
        ssh_bin: str = "ssh",
        spawn: Spawn = popen_spawn,
        port_finder: Callable[[], int] = find_free_port,
        probe: Callable[[str, int], bool] = tcp_probe,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        ready_timeout: float = 15.0,
        poll_interval: float = 0.1,
        terminate_timeout: float = 3.0,
        max_port_attempts: int = 5,
        on_event: EventCallback | None = None,
        helper_dir: str | Path | None = None,
    ) -> None:
        if conn.tunnel.kind is TunnelKind.NONE:
            raise TunnelNotNeeded(f"la conexión {conn.id} no usa túnel")
        build_ssh_command(conn, 1, ssh_bin, config_path="/dev/null")  # valida desde ya
        if jumpconf.jump_aliases(conn):
            jumpconf.build_jump_config(conn)
        if passphrase:
            askpass.check_passphrase(passphrase)
        self._conn = conn
        self._passphrase = passphrase or None
        self._ssh_bin = ssh_bin
        self._spawn = spawn
        self._port_finder = port_finder
        self._probe = probe
        self._sleep = sleep
        self._clock = clock
        self._ready_timeout = ready_timeout
        self._poll_interval = poll_interval
        self._terminate_timeout = terminate_timeout
        self._max_port_attempts = max_port_attempts
        self._on_event = on_event
        self._helper_dir = helper_dir
        self._helper: Path | None = None
        self._jump_config: Path | None = None
        self._proc: ProcessLike | None = None
        self._port: int | None = None
        self._state = TunnelState.IDLE
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._stop = threading.Event()

    def __repr__(self) -> str:
        return f"SshTunnelProcess(id={self._conn.id!r}, state={self._state.value})"

    @property
    def connection_id(self) -> str:
        return self._conn.id

    @property
    def state(self) -> TunnelState:
        return self._state

    @property
    def endpoint(self) -> Endpoint:
        if self._port is None or self._state is not TunnelState.OPEN:
            raise TunnelError("el túnel no está abierto")
        return (LOCAL_ADDR, self._port)

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _emit(self, kind: EventKind, message: str = "") -> None:
        emit(self._on_event, TunnelEvent(kind, self._conn.id, redact(message, [self._passphrase])))

    def is_alive(self) -> bool:
        proc = self._proc
        if self._state is not TunnelState.OPEN or proc is None:
            return False
        if proc.poll() is None:
            return True
        self._mark_down("el proceso ssh terminó")
        return False

    def _mark_down(self, message: str) -> None:
        with self._state_lock:
            if self._state is not TunnelState.OPEN:
                return
            self._state = TunnelState.DOWN
        self._emit(EventKind.DOWN, message)

    def open(self) -> Endpoint:
        with self._lock:
            if self.is_alive():
                return self.endpoint
            self._stop.clear()
            self._stop_proc()
            try:
                self._open_locked()
            except TunnelError as exc:
                self._stop_proc()
                self._cleanup_files()
                with self._state_lock:
                    self._state = TunnelState.DOWN
                self._emit(EventKind.FAILED, str(exc))
                raise
            self._emit(EventKind.OPENED, f"{LOCAL_ADDR}:{self._port}")
            return self.endpoint

    def _cleanup_files(self) -> None:
        askpass.remove_helper(self._helper)
        self._helper = None
        jumpconf.remove_config(self._jump_config)
        self._jump_config = None

    def _config_path(self) -> str | None:
        if not jumpconf.jump_aliases(self._conn):
            return None
        if self._jump_config is None:
            text = jumpconf.build_jump_config(
                self._conn,
                has_passphrase=self._passphrase is not None,
                includes=jumpconf.user_configs(),
            )
            path = jumpconf.write_config(text, self._helper_dir)
            try:
                jumpconf.check_config_path(str(path))
            except TunnelError:
                jumpconf.remove_config(path)
                raise
            self._jump_config = path
        return str(self._jump_config)

    def _env(self) -> dict[str, str] | None:
        if self._passphrase is None:
            return None
        if self._helper is None:
            self._helper = askpass.create_helper(self._helper_dir)
        return askpass.askpass_env(self._passphrase, self._helper)

    def _open_locked(self) -> None:
        last = ""
        config_path = self._config_path()
        for _ in range(self._max_port_attempts):
            port = self._port_finder()
            argv = build_ssh_command(
                self._conn,
                port,
                self._ssh_bin,
                has_passphrase=self._passphrase is not None,
                config_path=config_path,
            )
            try:
                self._proc = self._spawn(argv, self._env())
            except FileNotFoundError as exc:
                raise TunnelError(f"no se encontró el ejecutable {self._ssh_bin!r}") from exc
            except OSError as exc:
                raise TunnelError(f"no se pudo lanzar ssh: {exc.__class__.__name__}") from exc
            died = self._wait_ready(self._proc, port)
            if died is None:
                self._port = port
                with self._state_lock:
                    self._state = TunnelState.OPEN
                return
            last = died
            self._proc = None
            if not port_busy(died):
                raise TunnelError(f"ssh terminó antes de abrir el túnel: {died}")
        raise TunnelError(f"sin puerto local libre tras {self._max_port_attempts} intentos: {last}")

    def _wait_ready(self, proc: ProcessLike, port: int) -> str | None:
        """None si el túnel responde; texto de stderr redactado si ssh murió."""
        deadline = self._clock() + self._ready_timeout
        while True:
            if self._stop.is_set():
                self._kill(proc)
                raise TunnelError("apertura cancelada: el túnel se cerró")
            rc = proc.poll()
            if rc is None and self._probe(LOCAL_ADDR, port) and proc.poll() is None:
                return None
            if rc is not None or proc.poll() is not None:
                err = redact(proc.stderr_text(), [self._passphrase]) or "sin salida de error"
                return f"código {proc.poll()}: {err}"
            if self._clock() >= deadline:
                self._kill(proc)
                raise TunnelError(f"el túnel no quedó listo en {self._ready_timeout:g} s")
            self._sleep(self._poll_interval)

    def _kill(self, proc: ProcessLike) -> None:
        try:
            proc.kill()
            proc.wait(self._terminate_timeout)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _stop_proc(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(self._terminate_timeout)
        except subprocess.TimeoutExpired:
            self._kill(proc)
        except OSError:
            pass

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            self._stop_proc()
            self._cleanup_files()
            self._port = None
            with self._state_lock:
                was, self._state = self._state, TunnelState.CLOSED
            if was is not TunnelState.CLOSED:
                self._emit(EventKind.CLOSED, "túnel cerrado")
