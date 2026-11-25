# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Detecta cambios de forma en los contratos sin incrementar SCHEMA_VERSION.
import json
from pathlib import Path

from tdb_contracts import SCHEMA_VERSION
from tdb_contracts.schema import describe

HERE = Path(__file__).parent


def test_schema_matches_snapshot_for_current_version():
    snapshot = HERE / f"schema_v{SCHEMA_VERSION}.json"
    assert snapshot.exists(), (
        f"falta {snapshot.name}: al subir SCHEMA_VERSION genera el snapshot nuevo"
    )
    assert json.loads(snapshot.read_text()) == describe(), (
        "la forma de los contratos cambió: incrementa SCHEMA_VERSION y crea un snapshot nuevo, "
        "no edites el existente"
    )


def test_previous_snapshots_are_kept():
    versions = sorted(int(p.stem.split("_v")[1]) for p in HERE.glob("schema_v*.json"))
    assert versions == list(range(1, SCHEMA_VERSION + 1))
