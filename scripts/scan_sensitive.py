# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Busca datos reales de las conexiones (DataGrip y tdb) en lo que está en stage; no imprime valores.
"""Uso: python3 scripts/scan_sensitive.py [--tracked]

Sale con 0 sin coincidencias, 1 con coincidencias y 2 si no encontró de dónde sacar los datos.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

MIN_LENGTH = 4
GENERIC = frozenset(
    "localhost 127.0.0.1 0.0.0.0 root admin postgres mysql mariadb mongo mongodb test testing "
    "user local develop development production staging default database tdb tdb_test public "
    "id_rsa id_ed25519 ubuntu debian".split()
)
FIELDS = frozenset(("host", "user", "username", "database", "name", "keypath", "key", "secret_ref"))
URL = re.compile(r"jdbc:[a-z0-9+]+:(?:thin:)?//([^/:?;]+)(?::\d+)?(?:/([^?;]+))?", re.I)


def useful(value: str) -> bool:
    text = value.strip()
    return len(text) >= MIN_LENGTH and text.lower() not in GENERIC and not text.isdigit()


def expand(value: str) -> set[str]:
    """El valor y, si es una ruta de llave, también el nombre del archivo."""
    found = {value.strip()}
    if "/" in value:
        found.add(value.rstrip("/").rsplit("/", 1)[1])
    return {v for v in found if useful(v)}


def from_xml(path: Path) -> set[str]:
    terms: set[str] = set()
    for node in ET.parse(path).getroot().iter():  # noqa: S314
        for key, value in node.attrib.items():
            tag_name = key == "name" and node.tag in ("data-source", "sshConfig")
            if tag_name or (key.lower() in FIELDS and key != "name"):
                terms |= expand(value)
        text = (node.text or "").strip()
        if node.tag == "user-name":
            terms |= expand(text)
        elif node.tag == "jdbc-url" and (match := URL.search(text)):
            for group in match.groups():
                terms |= expand(group or "")
    return terms


def from_toml(path: Path) -> set[str]:
    terms: set[str] = set()

    def walk(value: object, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, k)
        elif isinstance(value, list):
            for v in value:
                walk(v, key)
        elif isinstance(value, str) and (key.lower() in FIELDS or key.lower().endswith("_path")):
            terms.update(expand(value))

    walk(tomllib.loads(path.read_text(encoding="utf-8")))
    return terms


def ignored(root: Path) -> set[str]:
    """Falsos positivos propios de esta máquina: uno por línea, fuera de lo versionado."""
    path = root / ".git" / "info" / "scan-ignore"
    if not path.is_file():
        return set()
    lines = (line.strip().lower() for line in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def sources(home: Path) -> list[Path]:
    return sorted(
        [
            *home.glob("DataGripProjects/*/.idea/dataSources*.xml"),
            *home.glob(".config/JetBrains/*/options/sshConfigs.xml"),
            *home.glob(".config/tdb/connections.toml"),
        ]
    )


def collect(paths: Iterable[Path]) -> set[str]:
    terms: set[str] = set()
    for path in paths:
        terms |= from_toml(path) if path.suffix == ".toml" else from_xml(path)
    return terms


def count_hits(text: str, terms: Iterable[str]) -> int:
    ordered = sorted(terms, key=len, reverse=True)
    if not ordered:
        return 0
    body = "|".join(re.escape(t) for t in ordered)
    return len(re.findall(rf"(?<![A-Za-z0-9])(?:{body})(?![A-Za-z0-9])", text, re.I))


def git(root: Path, *args: str) -> str:
    out = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        check=True,
        capture_output=True,
    )
    return out.stdout.decode("utf-8", errors="replace")


def scan(root: Path, terms: set[str], tracked: bool = False) -> dict[str, int]:
    """{archivo: coincidencias} sobre el contenido del índice (lo que se va a publicar)."""
    listing = (
        git(root, "ls-files", "-z")
        if tracked
        else git(root, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    )
    hits: dict[str, int] = {}
    for name in filter(None, listing.split("\0")):
        found = count_hits(f"{name}\n{git(root, 'show', f':{name}')}", terms)
        if found:
            hits[name] = found
    return hits


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[1]
    paths = sources(Path.home())
    terms = collect(paths)
    if not terms:
        print("sin fuentes de datos reales: no se puede escanear", file=sys.stderr)
        return 2
    skip = ignored(root)
    terms = {t for t in terms if t.lower() not in skip}
    hits = scan(root, terms, tracked="--tracked" in argv)
    summary = f"fuentes: {len(paths)} · términos: {len(terms)}"
    print(f"{summary} · archivos con coincidencias: {len(hits)}")
    for name, found in sorted(hits.items()):
        print(f"  {found:4d}  {name}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
