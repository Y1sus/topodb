# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta (sin red) del andamiaje de evals TLS: PKI efímera, partición por motor, humo y compose.
import ast
import shutil
import subprocess
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[1]
TEST_FILE = EVALS / "e2e" / "test_tls_auth_eval.py"
ENGINE_WORDS = ("mysql", "mariadb", "postgresql", "mongo")


def test_every_tls_auth_test_id_carries_exactly_one_engine():
    """Un id con dos motores (o ninguno) cae en otro grupo de run_evals.sh y deja de correr."""
    tree = ast.parse(TEST_FILE.read_text(encoding="utf-8"))
    tests = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]
    assert len(tests) >= 10
    for fn in tests:
        marks = {d.id for d in fn.decorator_list if isinstance(d, ast.Name)}
        assert marks & {"ENGINE", "SQL", "MONGO"}, f"{fn.name} sin parametrizar por motor"
        words = [w for w in ENGINE_WORDS if w in fn.name]
        if "MONGO" in marks:
            assert words in ([], ["mongo"]), fn.name
        else:
            assert words == [], f"{fn.name} lleva un motor en el nombre"


def test_smoke_and_harness_wiring():
    run = (EVALS / "run_evals.sh").read_text(encoding="utf-8")
    assert "test_tls_auth_smoke" in run
    for var in ("TDB_EVAL_TLS_DIR", "TDB_EVAL_TLS_CLIENT_DIR", "TDB_EVAL_PROXY_PASSWORD"):
        assert f"export {var}=" in run
    assert "make_tls_pki" in run
    compose = (EVALS / "docker-compose.yml").read_text(encoding="utf-8")
    for service in ("mysql-tls", "mariadb-tls", "postgres-tls", "mongo-tls", "socks-auth"):
        assert f"\n  {service}:" in compose
    assert "TDB_EVAL_PROXY_PASSWORD:?" in compose
    assert "-1" not in compose.split("socks-auth:", 1)[1].split("\n\n", 1)[0].split()


@pytest.mark.skipif(shutil.which("openssl") is None, reason="sin openssl")
def test_ephemeral_pki_chains_and_names(tmp_path):
    srv, cli, priv = tmp_path / "s", tmp_path / "c", tmp_path / "p"
    script = f'source "{EVALS}/tls_pki.sh" && make_tls_pki "{srv}" "{cli}" "{priv}"'
    subprocess.run(["bash", "-c", script], check=True, capture_output=True, timeout=60)  # noqa: S603, S607

    def verify(ca: Path, cert: Path) -> bool:
        cmd = ["openssl", "verify", "-CAfile", str(ca), str(cert)]
        return subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0  # noqa: S603

    assert verify(srv / "ca.pem", srv / "server.pem")
    assert verify(cli / "ca.pem", cli / "client.pem")
    assert not verify(cli / "ca.pem", cli / "badclient.pem")
    assert verify(cli / "ca2.pem", cli / "badclient.pem")
    san = subprocess.run(  # noqa: S603
        ["openssl", "x509", "-in", str(srv / "server.pem"), "-noout", "-ext", "subjectAltName"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    assert "DNS:mysql-tls" in san and "DNS:localhost" in san and "IP Address" not in san
    assert (cli / "client.key").stat().st_mode & 0o777 == 0o600
    assert not (srv / "ca.key").exists() and not list(srv.glob("*ca*.key"))
