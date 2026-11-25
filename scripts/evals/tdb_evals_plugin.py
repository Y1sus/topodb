# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Plugin pytest de evals: fixtures de entorno Docker, toxiproxy, ssh aislado y registro de umbrales.
# Se carga con `-p tdb_evals_plugin` desde run_evals.sh; no se importa desde los tests.
# ruff: noqa: S603, S607
from __future__ import annotations

import ipaddress
import json
import os
import socket
import subprocess
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib import request

import pytest

DB_USER = "tdb_test"
DB_PASSWORD = "tdb_test_pw"  # noqa: S105 - credencial fija solo para el entorno de pruebas
DB_NAME = "tdb_eval"

TARGETS = {
    "mysql": ("mysql", 3306),
    "mariadb": ("mariadb", 3306),
    "postgresql": ("postgres", 5432),
    "mongodb": ("mongodb", 27017),
}
TOXI_TARGETS = {
    "mysql": ("toxiproxy", 13306),
    "mariadb": ("toxiproxy", 13307),
    "postgresql": ("toxiproxy", 15432),
}
TOXI_NAMES = {"mysql": "mysql", "mariadb": "mariadb", "postgresql": "postgres"}

_OPS: dict[str, Callable[[float, float], bool]] = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "==": lambda a, b: a == b,
}

# HOME real del usuario, fijado al importar el plugin (antes de que ningún eval lo cambie).
REAL_HOME = Path(os.environ.get("HOME") or Path.home())
# Carpetas de tdb del usuario que ningún eval puede tocar (solo se compara presencia).
USER_TDB_DIRS = (
    REAL_HOME / ".local" / "state" / "tdb",
    REAL_HOME / ".local" / "share" / "tdb",
    REAL_HOME / ".config" / "tdb",
)

_state: dict[str, Any] = {"evals": {}, "passed": 0, "failed": 0, "skipped": 0, "t0": 0.0}


@dataclass(frozen=True)
class EvalEnv:
    host: str
    bastion_port: int
    socks_port: int
    toxi_port: int
    client_dir: Path
    passphrase: str
    project: str
    compose_file: str
    network: str

    @property
    def ssh_bin(self) -> str:
        return str(self.client_dir / "ssh")

    @property
    def key_plain(self) -> str:
        return str(self.client_dir / "id_plain")

    @property
    def key_enc(self) -> str:
        return str(self.client_dir / "id_enc")


class Recorder:
    """Declara umbrales por eval, los registra para results.jsonl y falla si no se cumplen."""

    def check(
        self, name: str, metrics: dict[str, float], thresholds: dict[str, tuple[str, float]]
    ) -> None:
        failures = []
        for key, (op, limit) in thresholds.items():
            value = metrics.get(key)
            if value is None or not _OPS[op](value, limit):
                failures.append(f"{key}={value} no cumple {op} {limit}")
        _state["evals"][name] = {
            "metrics": metrics,
            "thresholds": {k: [op, lim] for k, (op, lim) in thresholds.items()},
            "passed": not failures,
        }
        assert not failures, f"eval {name}: " + "; ".join(failures)


def wait_until(
    predicate: Callable[[], Any], timeout: float, interval: float = 0.05, what: str = "condición"
) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise TimeoutError(f"no se cumplió {what} en {timeout:g} s")
        time.sleep(interval)


class Toxiproxy:
    def __init__(self, host: str, port: int) -> None:
        self._base = f"http://{host}:{port}"
        self._touched: set[str] = set()

    def _req(self, method: str, path: str, body: dict | None = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = request.Request(  # noqa: S310
            self._base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with request.urlopen(req, timeout=5) as resp:  # noqa: S310
            raw = resp.read()
        return json.loads(raw) if raw else None

    def wait_ready(self, timeout: float = 30) -> None:
        wait_until(self._ping, timeout, 0.2, "toxiproxy listo")

    def _ping(self) -> bool:
        try:
            self._req("GET", "/version")
        except OSError:
            return False
        return True

    def add_latency(self, proxy: str, ms: int, stream: str = "downstream") -> None:
        self._touched.add(proxy)
        self._req(
            "POST",
            f"/proxies/{proxy}/toxics",
            {
                "name": f"lat-{stream}",
                "type": "latency",
                "stream": stream,
                "attributes": {"latency": ms, "jitter": 0},
            },
        )

    def set_enabled(self, proxy: str, enabled: bool) -> None:
        self._touched.add(proxy)
        self._req("POST", f"/proxies/{proxy}", {"enabled": enabled})

    def reset(self) -> None:
        """Limpia solo los proxies tocados: los evals por motor corren en paralelo."""
        for proxy in sorted(self._touched):
            for toxic in self._req("GET", f"/proxies/{proxy}/toxics") or []:
                self._req("DELETE", f"/proxies/{proxy}/toxics/{toxic['name']}")
            self._req("POST", f"/proxies/{proxy}", {"enabled": True})
        self._touched.clear()

    def reset_all(self) -> None:
        self._req("POST", "/reset")


class BastionCtl:
    def __init__(self, env: EvalEnv, compose: Callable[..., Any]) -> None:
        self._env = env
        self._compose = compose

    def kill(self) -> None:
        self._compose("kill", "bastion")

    def start(self, timeout: float = 60) -> None:
        self._compose("start", "bastion")
        wait_until(self._banner, timeout, 0.2, "sshd del bastión")

    def _banner(self) -> bool:
        try:
            with socket.create_connection((self._env.host, self._env.bastion_port), 2) as s:
                s.settimeout(2)
                return s.recv(4) == b"SSH-"
        except OSError:
            return False

    def running(self) -> bool:
        return self._banner()


def docker_env() -> dict[str, str]:
    """Entorno de docker con el HOME real: el CLI lee ~/.docker con un HOME temporal."""
    return {**os.environ, "HOME": str(REAL_HOME), "DOCKER_CONFIG": str(REAL_HOME / ".docker")}


def user_tdb_files() -> set[str]:
    """Rutas de archivos presentes en las carpetas de tdb del usuario (sin leer contenido)."""
    found: set[str] = set()
    for base in USER_TDB_DIRS:
        if base.is_dir():
            found.update(str(p) for p in base.rglob("*") if p.is_file())
    return found


def listening_addrs(port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Direcciones de enlace de los sockets TCP en LISTEN en `port` (lee /proc/net/tcp*)."""
    found: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for name in ("tcp", "tcp6"):
        try:
            lines = Path(f"/proc/net/{name}").read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            local, state = fields[1], fields[3]
            addr_hex, port_hex = local.rsplit(":", 1)
            if state != "0A" or int(port_hex, 16) != port:
                continue
            raw = bytes.fromhex(addr_hex)
            if len(raw) == 4:
                found.append(ipaddress.IPv4Address(raw[::-1]))
            else:
                words = [raw[i : i + 4][::-1] for i in range(0, 16, 4)]
                v6 = ipaddress.IPv6Address(b"".join(words))
                found.append(v6.ipv4_mapped or v6)
    return found


def sql_select1(engine: str, host: str, port: int, timeout: int = 10) -> int:
    if engine == "postgresql":
        import psycopg

        with psycopg.connect(
            host=host,
            port=port,
            user=DB_USER,
            password=DB_PASSWORD,
            dbname=DB_NAME,
            connect_timeout=timeout,
            sslmode="disable",
        ) as conn:
            return conn.execute("SELECT 1").fetchone()[0]
    import pymysql

    conn = pymysql.connect(
        host=host,
        port=port,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        connect_timeout=timeout,
        read_timeout=timeout,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            return cur.fetchone()[0]
    finally:
        conn.close()


def raw_handshake(engine: str, host: str, port: int, timeout: float = 10) -> bool:
    """Handshake TCP crudo: saludo MySQL (protocolo 10) o respuesta a SSLRequest de PostgreSQL."""
    with socket.create_connection((host, port), timeout) as sock:
        sock.settimeout(timeout)
        if engine == "postgresql":
            sock.sendall(bytes.fromhex("0000000804d2162f"))
            return sock.recv(1) in (b"N", b"S")
        head = sock.recv(5)
        return len(head) == 5 and head[4] == 10


def query_visible(engine: str, host: str, port: int, marker: str) -> bool:
    """True si el servidor ejecuta la sentencia con `marker` (en PG, que usa cursor con nombre, el
    texto activo es FETCH: también cuenta una sesión dormida en pg_sleep)."""
    if engine == "postgresql":
        import psycopg

        with psycopg.connect(
            host=host,
            port=port,
            user=DB_USER,
            password=DB_PASSWORD,
            dbname=DB_NAME,
            connect_timeout=10,
            sslmode="disable",
            autocommit=True,
        ) as conn:
            row = conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE pid <> pg_backend_pid() "
                "AND state = 'active' AND (query LIKE %s OR wait_event = 'PgSleep')",
                (f"%{marker}%",),
            ).fetchone()
            return row[0] > 0
    import pymysql

    conn = pymysql.connect(
        host=host,
        port=port,
        user=DB_USER,
        password=DB_PASSWORD,
        database=DB_NAME,
        connect_timeout=10,
        read_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW FULL PROCESSLIST")
            return any(
                marker in (row[7] or "") and row[4] != "Sleep"
                for row in cur.fetchall()
                if row[7] != "SHOW FULL PROCESSLIST"
            )
    finally:
        conn.close()


@pytest.fixture(scope="session")
def eval_env() -> EvalEnv:
    if "TDB_EVAL_BASTION_PORT" not in os.environ:
        pytest.skip("evals de integración: ejecutar con scripts/evals/run_evals.sh")
    e = os.environ
    return EvalEnv(
        host=e["TDB_EVAL_HOST"],
        bastion_port=int(e["TDB_EVAL_BASTION_PORT"]),
        socks_port=int(e["TDB_EVAL_SOCKS_PORT"]),
        toxi_port=int(e["TDB_EVAL_TOXI_PORT"]),
        client_dir=Path(e["TDB_EVAL_CLIENT_DIR"]),
        passphrase=e["TDB_EVAL_KEY_PASSPHRASE"],
        project=e["TDB_EVAL_COMPOSE_PROJECT"],
        compose_file=e["TDB_EVAL_COMPOSE_FILE"],
        network=e["TDB_EVAL_NETWORK"],
    )


@pytest.fixture(autouse=True)
def _isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """HOME y XDG_* temporales por prueba: ningún eval toca el estado ni la config del usuario."""
    home = tmp_path_factory.mktemp("evhome")
    for var, sub in (
        ("XDG_STATE_HOME", ".local/state"),
        ("XDG_DATA_HOME", ".local/share"),
        ("XDG_CONFIG_HOME", ".config"),
        ("XDG_CACHE_HOME", ".cache"),
    ):
        monkeypatch.setenv(var, str(home / sub))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TDB_DATA_DIR", str(home / ".local/share/tdb"))
    monkeypatch.setenv("TDB_CONFIG_DIR", str(home / ".config/tdb"))
    return home


@pytest.fixture(scope="session", autouse=True)
def _user_tdb_guard() -> Any:
    """Avisa si aparecen archivos nuevos en las carpetas de tdb del usuario durante la corrida.

    Solo compara presencia (el usuario usa tdb a la vez y puede escribir ahí): es un aviso.
    """
    before = user_tdb_files()
    yield
    created = sorted(user_tdb_files() - before)
    if created:
        msg = "archivos nuevos en las carpetas de tdb del usuario durante los evals: " + ", ".join(
            created
        )
        print(f"\n[aviso aislamiento] {msg}")
        warnings.warn(msg, stacklevel=1)


@pytest.fixture(scope="session")
def mongo_port() -> int:
    """Puerto publicado en 127.0.0.1 del MongoDB de evals (run_evals.sh lo elige libre)."""
    return int(os.environ.get("TDB_EVAL_MONGO_PORT", "27117"))


@pytest.fixture(scope="session")
def mongo_client(mongo_port: int) -> Any:
    """Cliente pymongo de siembra y verificación, independiente de tdb."""
    pymongo = pytest.importorskip("pymongo")
    client = pymongo.MongoClient(
        host=os.environ.get("TDB_EVAL_HOST", "127.0.0.1"),
        port=mongo_port,
        username=DB_USER,
        password=DB_PASSWORD,
        authSource="admin",
        directConnection=True,
        serverSelectionTimeoutMS=2000,
    )
    deadline = time.monotonic() + 60
    while True:
        try:
            client.admin.command("ping")
            break
        except Exception:  # noqa: BLE001
            if time.monotonic() > deadline:
                client.close()
                if "TDB_EVAL_BASTION_PORT" in os.environ:
                    pytest.fail("MongoDB de evals no responde con autenticación")
                pytest.skip(
                    "MongoDB de evals no disponible (docker compose -p tdb-evals up -d mongodb)"
                )
            time.sleep(0.5)
    yield client
    client.close()


@pytest.fixture(scope="session")
def record() -> Recorder:
    return Recorder()


@pytest.fixture(scope="session")
def waiter() -> Callable[..., Any]:
    return wait_until


@pytest.fixture(scope="session")
def sql() -> Any:
    class Sql:
        select1 = staticmethod(sql_select1)
        handshake = staticmethod(raw_handshake)
        query_visible = staticmethod(query_visible)
        user, password, database = DB_USER, DB_PASSWORD, DB_NAME

    return Sql


@pytest.fixture(scope="session")
def listeners() -> Callable[[int], list]:
    return listening_addrs


@pytest.fixture(scope="session")
def compose(eval_env: EvalEnv) -> Callable[..., subprocess.CompletedProcess[str]]:
    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", "compose", "-p", eval_env.project, "-f", eval_env.compose_file, *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
            env=docker_env(),
        )

    return run


@pytest.fixture
def bastion(eval_env: EvalEnv, compose: Callable[..., Any]) -> Any:
    ctl = BastionCtl(eval_env, compose)
    yield ctl
    if not ctl.running():
        ctl.start()


@pytest.fixture
def toxi(eval_env: EvalEnv) -> Any:
    client = Toxiproxy(eval_env.host, eval_env.toxi_port)
    client.wait_ready()
    yield client
    client.reset()


@pytest.fixture(scope="session")
def host_external_ip(eval_env: EvalEnv) -> str:
    """IP del gateway de la red de evals: interfaz del host que no es loopback."""
    out = subprocess.run(
        [
            "docker",
            "network",
            "inspect",
            eval_env.network,
            "-f",
            "{{(index .IPAM.Config 0).Gateway}}",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=docker_env(),
    )
    ip = out.stdout.strip()
    if out.returncode != 0 or not ip:
        pytest.skip("sin IP no-loopback del host")
    return ip


@pytest.fixture(scope="session")
def make_conn(eval_env: EvalEnv) -> Callable[..., Any]:
    from tdb_contracts import Connection

    def build(
        engine: str,
        tunnel: str = "ssh",
        *,
        toxiproxy: bool = False,
        key: str = "plain",
        secret_ref: str | None = None,
    ) -> Any:
        host, port = (TOXI_TARGETS if toxiproxy else TARGETS)[engine]
        identity = eval_env.key_plain if key == "plain" else eval_env.key_enc
        blocks: dict[str, dict] = {
            "ssh": {
                "kind": "ssh",
                "ssh": {
                    "host": eval_env.host,
                    "port": eval_env.bastion_port,
                    "user": "tunnel",
                    "identity_file": identity,
                },
            },
            "jump": {
                "kind": "ssh",
                "ssh": {
                    "host": "inner",
                    "port": 22,
                    "user": "tunnel",
                    "jump": f"tunnel@localhost:{eval_env.bastion_port}",
                    "identity_file": identity,
                },
            },
            "proxy": {
                "kind": "proxy",
                "proxy": {"host": eval_env.host, "port": eval_env.socks_port},
            },
        }
        data: dict[str, Any] = {
            "id": f"eval-{engine}",
            "name": f"eval {engine}",
            "engine": engine,
            "host": host,
            "port": port,
            "user": DB_USER,
            "database": DB_NAME,
            "environment": "local",
            "tunnel": blocks[tunnel],
        }
        if secret_ref:
            data["secret_ref"] = secret_ref
        return Connection.from_dict(data)

    return build


@pytest.fixture
def open_tunnel(eval_env: EvalEnv) -> Any:
    """Abre un túnel real con ssh aislado; devuelve (túnel, eventos). Cierra al terminar."""
    from tdb_tunnel import make_tunnel

    opened: list[Any] = []

    def factory(conn: Any, passphrase: str | None = None, *, open_now: bool = True, **kw: Any):
        events: list[Any] = []
        if conn.tunnel.kind.value == "ssh":
            kw.setdefault("ssh_bin", eval_env.ssh_bin)
        tunnel = make_tunnel(conn, passphrase, on_event=events.append, **kw)
        opened.append(tunnel)
        if open_now:
            tunnel.open()
        return tunnel, events

    yield factory
    for tunnel in opened:
        tunnel.close()


@pytest.fixture
def driver_factory(make_conn: Callable[..., Any], open_tunnel: Callable[..., Any]) -> Any:
    """Túnel ssh real + open_driver; devuelve un objeto con driver, túnel, eventos y endpoint."""
    from types import SimpleNamespace

    from tdb_driver import open_driver

    drivers: list[Any] = []

    def factory(engine: str, tunnel: str = "ssh", *, toxiproxy: bool = False, **kw: Any):
        conn = make_conn(engine, tunnel, toxiproxy=toxiproxy)
        tun, events = open_tunnel(conn)
        kw.setdefault("database", DB_NAME)
        driver = open_driver(conn, DB_PASSWORD, tun.endpoint, **kw)
        drivers.append(driver)
        return SimpleNamespace(
            conn=conn, driver=driver, tunnel=tun, events=events, endpoint=tun.endpoint
        )

    yield factory
    for driver in drivers:
        try:
            driver.close()
        except Exception:  # noqa: BLE001, S110
            pass


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "destructive: mata el bastión; corre solo, en serie")
    config.addinivalue_line("markers", "timing: mide latencia de teclas; corre solo, en serie")


TIMING_TESTS = (
    "test_tui_exit_responsive",
    "test_tui_exit_escape_cancels",
    "test_tui_phase5_autocomplete",
)


def pytest_itemcollected(item: pytest.Item) -> None:
    """Marca los tests que deben correr solos: matan el bastión o miden latencia de teclas."""
    if "bastion" in getattr(item, "fixturenames", ()):
        item.add_marker(pytest.mark.destructive)
    if item.name.startswith(TIMING_TESTS):
        item.add_marker(pytest.mark.timing)


def pytest_sessionstart(session: pytest.Session) -> None:
    _state["t0"] = time.monotonic()


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.when == "call":
        _state["passed" if report.passed else "failed"] += 1
    elif report.when == "setup":
        if report.failed:
            _state["failed"] += 1
        elif report.skipped:
            _state["skipped"] += 1


def _write_report(path: str, evals: dict[str, Any], session: pytest.Session) -> None:
    out = {
        "cases": _state["passed"] + _state["failed"],
        "passed": _state["passed"],
        "failed": _state["failed"],
        "skipped": _state["skipped"],
        "duration_s": round(time.monotonic() - _state["t0"], 1),
        "evals": evals,
    }
    Path(path).write_text(json.dumps(out), encoding="utf-8")


def pytest_sessionfinish(session: pytest.Session) -> None:
    path = os.environ.get("TDB_EVAL_REPORT")
    if not path:
        return
    _write_report(path, dict(_state["evals"]), session)
