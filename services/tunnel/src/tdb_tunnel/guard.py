# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Guardián de ssh: lanza el comando y lo mata si tdb muere (EOF en la tubería) o llega SIGTERM.
# Script autónomo (solo stdlib): se ejecuta como `python -I -S guard.py <fd> -- <argv...>`.
from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import time

TICK = 0.2
GRACE = 2.0
PR_SET_PDEATHSIG = 1
_stop = False
_wake_w = -1


def _on_chld(signum: int, frame: object) -> None:
    """Despierta el select al instante: si no, el parent vería vivo un ssh ya muerto hasta TICK."""
    try:
        os.write(_wake_w, b"x")
    except OSError:
        pass


def _on_signal(signum: int, frame: object) -> None:
    global _stop
    _stop = True


def _pdeathsig_preexec(guard_pid: int):
    """En Linux, el hijo recibe SIGKILL si el guardián muere. En macOS no existe: no hace nada."""

    def preexec() -> None:
        try:
            import ctypes

            libc = ctypes.CDLL(None, use_errno=True)
            if libc.prctl(PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0) == 0 and (
                os.getppid() != guard_pid
            ):
                os._exit(1)
        except (OSError, AttributeError):
            pass

    return preexec if sys.platform.startswith("linux") else None


def _shutdown(child: subprocess.Popen[bytes], *, group: bool = False) -> int:
    """Termina a ssh. Con `group` (tdb murió) también a sus descendientes: saltos de ProxyJump."""
    if group:
        try:
            os.killpg(os.getpgrp(), signal.SIGTERM)  # el guardián ya tiene manejador: sobrevive
        except OSError:
            pass
    if child.poll() is None:
        child.terminate()
        deadline = time.monotonic() + GRACE
        while child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
    if group:
        os.killpg(os.getpgrp(), signal.SIGKILL)  # último recurso: también mata al guardián
    if child.poll() is None:
        child.kill()
        child.wait()
    rc = child.returncode
    return 128 - rc if rc < 0 else rc


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--" or not argv[0].isdigit():
        sys.stderr.write("uso: guard.py <fd> -- <comando...>\n")
        return 2
    fd = int(argv[0])
    cmd = argv[2:]
    global _wake_w
    wake_r, _wake_w = os.pipe()
    os.set_blocking(wake_r, False)
    os.set_blocking(_wake_w, False)
    signal.signal(signal.SIGCHLD, _on_chld)
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, _on_signal)
    try:
        child = subprocess.Popen(  # noqa: S603
            cmd,
            stdin=subprocess.DEVNULL,
            preexec_fn=_pdeathsig_preexec(os.getpid()),  # noqa: PLW1509
        )
    except OSError as exc:
        sys.stderr.write(f"no se pudo lanzar {cmd[0]}: {exc.strerror}\n")
        return 127
    while child.poll() is None:
        if _stop:
            return _shutdown(child)
        try:
            ready, _, _ = select.select([fd, wake_r], [], [], TICK)
            if wake_r in ready:
                os.read(wake_r, 64)
            if fd in ready and not os.read(fd, 1):
                return _shutdown(child, group=True)
        except (OSError, ValueError):
            return _shutdown(child, group=True)
    rc = child.returncode
    return 128 - rc if rc < 0 else rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
