# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# «Probar conexión»: túnel y driver temporales con las rutas de la sesión, sin estado ni efectos.
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from tdb_contracts import Connection
from tdb_driver import open_driver
from tdb_secrets import Secret, SecretStore
from tdb_tunnel import make_tunnel

from tdb_session import _open
from tdb_session.api import ConnectFailed, PasswordPrompt

PROBE_TIMEOUT = 10.0


@dataclass(frozen=True)
class TestResult:
    """Resultado de la sonda. `tls` es el cifrado negociado (None si la conexión es sin TLS)."""

    __test__ = False

    ok: bool
    version: str | None = None
    latency_ms: float | None = None
    tls: str | None = None
    error: str | None = None


class _Job:
    """Recursos de la sonda: los cierra el worker al terminar o quien abandone la espera."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._abandoned = False
        self._res: _open.Resources | None = None

    def adopt(self, res: _open.Resources) -> None:
        with self._lock:
            keep = not self._abandoned
            if keep:
                self._res = res
        if not keep:
            _open.close_quietly(res.driver, res.tunnel)

    def release(self, *, abandon: bool = False) -> None:
        """Cierra los recursos; con `abandon` lo hace en un hilo para no bloquear a quien espera."""
        with self._lock:
            self._abandoned = self._abandoned or abandon
            res, self._res = self._res, None
        if res is None:
            return
        if abandon:
            threading.Thread(
                target=_open.close_quietly, args=(res.driver, res.tunnel), daemon=True
            ).start()
        else:
            _open.close_quietly(res.driver, res.tunnel)


def _secrets(
    connection: Connection,
    password: str | None,
    proxy_password: str | None,
    store: SecretStore | None,
    prompt: PasswordPrompt | None,
) -> tuple[Secret | None, Secret | None]:
    if password is not None:
        pw = Secret(password) if password else None
    else:
        pw = _open.resolve_password(connection, store, prompt).secret
    if proxy_password is not None and connection.tunnel.proxy is not None:
        tunnel_secret: Secret | None = Secret(proxy_password) if proxy_password else None
    else:
        tunnel_secret = _open.resolve_passphrase(connection, store)
    return pw, tunnel_secret


def _run(
    job: _Job,
    out: dict[str, Any],
    connection: Connection,
    read_only: bool,
    pw: Secret | None,
    tunnel_secret: Secret | None,
    tunnel_factory: Callable[..., Any],
    driver_factory: Callable[..., Any],
    timeout: float,
    clock: Callable[[], float],
) -> None:
    secrets = (pw, tunnel_secret)
    try:
        res = _open.establish(
            connection,
            read_only,
            pw,
            tunnel_secret,
            tunnel_factory=tunnel_factory,
            driver_factory=driver_factory,
            connect_timeout=timeout * 0.8,
            on_tunnel_event=lambda _event: None,
        )
        job.adopt(res)
        start = clock()
        version = res.driver.probe_version()
        latency = (clock() - start) * 1000.0
        info = getattr(res.driver, "tls_info", None)
        out["result"] = TestResult(
            True, str(version), round(latency, 3), info() if callable(info) else None
        )
    except ConnectFailed as exc:
        out["result"] = TestResult(False, error=_open.scrub(_open.plain(exc), secrets))
    except Exception as exc:  # noqa: BLE001
        out["result"] = TestResult(False, error=_open.describe(exc, secrets))
    finally:
        job.release()


def test_connection(
    connection: Connection,
    password: str | None = None,
    *,
    proxy_password: str | None = None,
    read_only: bool = False,
    secret_store: SecretStore | None = None,
    prompt: PasswordPrompt | None = None,
    tunnel_factory: Callable[..., Any] = make_tunnel,
    driver_factory: Callable[..., Any] = open_driver,
    timeout: float = PROBE_TIMEOUT,
    clock: Callable[[], float] = time.perf_counter,
    store_factory: Callable[[], SecretStore] = SecretStore,
) -> TestResult:
    """Abre túnel y driver temporales, consulta la versión y los cierra siempre.

    No registra historial, no emite eventos de sesión, no escribe el llavero ni la configuración.
    Bloqueante (la tui lo llama desde un worker). `read_only` es el de la política del formulario.
    `password` y `proxy_password` son los valores escritos en el formulario; sin ellos se leen del
    llavero (solo lectura) o del `prompt`.
    """
    if timeout <= 0:
        raise ValueError("timeout debe ser > 0")
    store = secret_store
    if store is None:
        try:
            store = store_factory()
        except Exception:  # noqa: BLE001
            store = None
    try:
        pw, tunnel_secret = _secrets(connection, password, proxy_password, store, prompt)
    except ConnectFailed as exc:
        return TestResult(False, error=str(exc))
    job, out = _Job(), {}
    worker = threading.Thread(
        target=_run,
        args=(job, out, connection, read_only, pw, tunnel_secret, tunnel_factory, driver_factory)
        + (timeout, clock),
        name="tdb-test-connection",
        daemon=True,
    )
    worker.start()
    try:
        worker.join(timeout)
    except BaseException:
        job.release(abandon=True)
        raise
    if worker.is_alive():
        job.release(abandon=True)
        return TestResult(False, error=f"tiempo agotado ({timeout:g} s) probando '{connection.id}'")
    return out.get("result") or TestResult(False, error="la sonda terminó sin resultado")


test_connection.__test__ = False  # type: ignore[attr-defined]
