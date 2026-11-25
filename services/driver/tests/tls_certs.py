# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Genera una CA de prueba efímera en un directorio temporal (nunca se versionan llaves).
from __future__ import annotations

import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def write_ca(directory: Path) -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "tdb-test-ca")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = directory / "ca.pem"
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return str(path)


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def make_pki(
    directory: Path, host: str = "db.prod.example", *, expired: bool = False
) -> dict[str, str]:
    """CA, certificado de servidor (SAN = host) y otra CA ajena, efímeros en `directory`."""
    now = datetime.datetime.now(datetime.UTC)

    def ca(cn: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (
            x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(_name(cn))
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=2))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        return key, cert

    ca_key, ca_cert = ca("tdb-test-ca")
    _, other_cert = ca("tdb-otra-ca")
    skey = ec.generate_private_key(ec.SECP256R1())
    end = now - datetime.timedelta(hours=1) if expired else now + datetime.timedelta(days=1)
    scert = (
        x509.CertificateBuilder()
        .subject_name(_name(host))
        .issuer_name(ca_cert.subject)
        .public_key(skey.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=2))
        .not_valid_after(end)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    paths = {"ca": "ca.pem", "other_ca": "otra.pem", "cert": "srv.pem", "key": "srv.key"}
    pem = serialization.Encoding.PEM
    (directory / paths["ca"]).write_bytes(ca_cert.public_bytes(pem))
    (directory / paths["other_ca"]).write_bytes(other_cert.public_bytes(pem))
    (directory / paths["cert"]).write_bytes(scert.public_bytes(pem))
    (directory / paths["key"]).write_bytes(
        skey.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return {k: str(directory / v) for k, v in paths.items()}
