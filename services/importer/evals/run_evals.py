# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de importer: propiedades sobre 300 proyectos DataGrip sintéticos, mutaciones y corpus fijo.
# ruff: noqa: S311
from __future__ import annotations

import importlib.util
import json
import random
import re
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))
sys.path.insert(0, str(HERE.parents[1] / "config" / "src"))

_spec = importlib.util.spec_from_file_location("importer_synth", HERE / "synth.py")
assert _spec and _spec.loader
synth = importlib.util.module_from_spec(_spec)
sys.modules["importer_synth"] = synth
_spec.loader.exec_module(synth)

from tdb_config import load_dir  # noqa: E402
from tdb_contracts import Connection  # noqa: E402
from tdb_contracts._validate import SLUG_RE  # noqa: E402
from tdb_importer import (  # noqa: E402
    ImporterError,
    ImportReport,
    apply_import,
    import_datagrip,
)

THRESHOLD = 1.0
SEED = 20260101
PROJECTS = 300
HOME = "/home/evaluser"


def _expected_conn(it: Any) -> dict[str, Any]:
    return {
        "name": it.name.strip(),
        "engine": it.engine,
        "host": it.host,
        "port": it.port,
        "database": it.database,
        "user": it.user,
        "folder": it.group.strip(),
        "tunnel": synth.tunnel_expected(it, HOME),
    }


def _actual_conn(c: Connection) -> dict[str, Any]:
    ssh = c.tunnel.ssh
    return {
        "name": c.name,
        "engine": c.engine.value,
        "host": c.host,
        "port": c.port,
        "database": c.database,
        "user": c.user,
        "folder": c.folder,
        "tunnel": None
        if ssh is None
        else {
            "host": ssh.host,
            "port": ssh.port,
            "user": ssh.user,
            "identity_file": ssh.identity_file,
        },
    }


def _project_checks(i: int, rng: random.Random) -> dict[str, bool]:
    items, cfgs = synth.random_project(rng, i)
    out: dict[str, bool] = {}
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        idea, ssh = synth.write_project(base, items, cfgs)
        try:
            res = import_datagrip(idea, ssh_configs=ssh)
        except Exception:
            return dict.fromkeys(
                (
                    "sin_excepcion",
                    "ids",
                    "contratos",
                    "oraculo",
                    "tunel",
                    "ida_vuelta",
                    "sin_secretos",
                    "respaldo",
                ),
                False,
            )
        out["sin_excepcion"] = True
        ids = [c.id for c in res.connections]
        out["ids"] = len(set(ids)) == len(ids) and all(SLUG_RE.fullmatch(x) for x in ids)
        out["contratos"] = all(Connection.from_dict(c.to_dict()) == c for c in res.connections)
        want = [_expected_conn(it) for it in items if it.ok]
        out["oraculo"] = [_actual_conn(c) for c in res.connections] == want and len(
            res.report.skipped
        ) == sum(not it.ok for it in items)
        cfg_ids = {c.id for c in cfgs}
        out["tunel"] = all(
            c.tunnel.ssh is not None and it.cfg_id in cfg_ids
            for c, it in zip(
                [c for c in res.connections if c.tunnel.ssh is not None],
                [it for it in items if it.ok and it.ssh == "ok"],
                strict=False,
            )
        ) and sum(c.tunnel.ssh is not None for c in res.connections) == sum(
            1 for it in items if it.ok and it.ssh == "ok"
        )
        try:
            apply_import(res, base / "cfg")
            cfg, pols = load_dir(base / "cfg")
            out["ida_vuelta"] = (
                cfg.connections == res.connections
                and cfg.environments == res.environments
                and set(pols) == {e.policy for e in res.environments}
            )
        except Exception:
            out["ida_vuelta"] = False
        out["sin_secretos"] = _no_secrets(res, base / "cfg")
        out["respaldo"] = _backup_check(res, base / "cfg2")
    return out


def _no_secrets(res: Any, cfg_dir: Path) -> bool:
    from tdb_importer.report import to_json, to_text

    blob = repr(res) + to_text(res.report) + json.dumps(to_json(res.report))
    if cfg_dir.exists():
        blob += "".join(p.read_text(encoding="utf-8") for p in cfg_dir.iterdir())
    return synth.CANARY not in blob


def _backup_check(res: Any, cfg_dir: Path) -> bool:
    if len(res.connections) < 2:
        return True
    half = type(res)(res.connections[:1], res.environments, res.report)
    try:
        apply_import(half, cfg_dir)
        before = (cfg_dir / "connections.toml").read_bytes()
        rep = apply_import(res, cfg_dir, merge=True)
        bak = cfg_dir / "connections.toml.bak"
        return bool(rep.added) and bak.exists() and bak.read_bytes() == before
    except Exception:
        return False


def _mutation_base() -> tuple[list[Any], list[Any]]:
    cfg = synth.Cfg("cfg-m", "bastion.example.test", "22", "deploy", "KEY_PAIR", "~/.ssh/k")
    items = [
        synth.Item(
            "Uno",
            "Local",
            "mysql.8",
            "jdbc:mysql://localhost:3306",
            "root",
            uuid="u1",
            ssh="ok",
            cfg_id="cfg-m",
            cfg=cfg,
        ),
        synth.Item(
            "Dos",
            "Develop",
            "postgresql",
            "jdbc:postgresql://localhost:5432/postgres",
            "pg",
            engine="postgresql",
            port=5432,
            database="postgres",
            uuid="u2",
        ),
        synth.Item(
            "Tres",
            "Production",
            "mariadb",
            "jdbc:mariadb://localhost:3307",
            "root",
            engine="mariadb",
            port=3307,
            uuid="u3",
        ),
    ]
    return items, [cfg]


def _sub(text: str, pattern: str, repl: str = "") -> str:
    return re.sub(pattern, repl, text, count=1)


# nombre: (archivo, función, resultado esperado: "error" o (importadas, saltadas, con_túnel))
MUTATIONS: list[tuple[str, str, Any, Any]] = [
    ("sin_driver", "ds", lambda t: _sub(t, r"<driver-ref>.*?</driver-ref>"), (2, 1, 0)),
    ("sin_jdbc_url", "ds", lambda t: _sub(t, r"<jdbc-url>.*?</jdbc-url>"), (2, 1, 0)),
    (
        "url_vacia",
        "ds",
        lambda t: _sub(t, r"<jdbc-url>.*?</jdbc-url>", "<jdbc-url></jdbc-url>"),
        (2, 1, 0),
    ),
    ("sin_usuario", "loc", lambda t: _sub(t, r"<user-name>.*?</user-name>"), (2, 1, 0)),
    ("nombre_vacio", "ds", lambda t: _sub(t, r'name="Uno"', 'name=""'), (2, 1, 0)),
    ("sin_grupo", "ds", lambda t: _sub(t, r' group="Local"'), (3, 0, 1)),
    ("sin_uuid", "ds", lambda t: t.replace(' uuid="u1"', "").replace(' uuid="u2"', ""), (3, 0, 1)),
    (
        "ssh_id_vacio",
        "loc",
        lambda t: _sub(t, r"<ssh-config-id>.*?</ssh-config-id>", "<ssh-config-id></ssh-config-id>"),
        (3, 0, 0),
    ),
    ("ssh_sin_enabled", "loc", lambda t: _sub(t, r"<enabled>.*?</enabled>"), (3, 0, 0)),
    (
        "ssh_sin_bloque",
        "loc",
        lambda t: _sub(t, r"<ssh-properties>.*?</ssh-properties>"),
        (3, 0, 0),
    ),
    ("cfg_host_vacio", "ssh", lambda t: _sub(t, r'host="[^"]*"', 'host=""'), (2, 1, 0)),
    ("cfg_auth_ausente", "ssh", lambda t: _sub(t, r'authType="[^"]*"', ""), (3, 0, 1)),
    ("cfg_auth_rara", "ssh", lambda t: _sub(t, r'authType="[^"]*"', 'authType="OTRO"'), (2, 1, 0)),
    ("cfg_puerto_texto", "ssh", lambda t: _sub(t, r'port="[^"]*"', 'port="abc"'), (2, 1, 0)),
    ("sin_data_sources", "ds", lambda t: _sub(t, r"<data-source.*</data-source>"), (0, 0, 0)),
    ("ds_truncado", "ds", lambda t: t[: len(t) // 2], "error"),
    ("ds_vacio", "ds", lambda t: "", "error"),
    ("local_malformado", "loc", lambda t: t.replace("</project>", ""), "error"),
    ("ssh_malformado", "ssh", lambda t: t[:-20], "error"),
    (
        "entidad_externa",
        "ds",
        lambda t: (
            '<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
            + t.split("?>", 1)[1].replace("<project", '<project a="&x;"', 1)
        ),
        "error",
    ),
    (
        "bomba_entidades",
        "ds",
        lambda t: (
            '<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
            + t.split("?>", 1)[1].replace("<project", '<project a="&b;"', 1)
        ),
        "error",
    ),
]


def _mutation_check(name: str, which: str, fn: Any, expect: Any) -> bool:
    items, cfgs = _mutation_base()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        idea, ssh = synth.write_project(base, items, cfgs)
        target = {
            "ds": idea / "dataSources.xml",
            "loc": idea / "dataSources.local.xml",
            "ssh": ssh,
        }[which]
        target.write_text(fn(target.read_text(encoding="utf-8")), encoding="utf-8")
        try:
            res = import_datagrip(idea, ssh_configs=ssh)
        except ImporterError as exc:
            msg = str(exc)
            return expect == "error" and "Traceback" not in msg and tmp not in msg
        except Exception:
            return False
        if expect == "error":
            return False
        imported, skipped, tunnels = expect
        r = res.report
        return (
            (len(r.imported), len(r.skipped)) == (imported, skipped)
            and sum(i.has_tunnel for i in r.imported) == tunnels
            and all(s.reason for s in r.skipped)
        )


def _corpus_checks() -> dict[str, bool]:
    items, cfgs = synth.corpus_30()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        idea, ssh = synth.write_project(base, items, cfgs)
        res = import_datagrip(idea, ssh_configs=ssh)
        r: ImportReport = res.report
        engines = Counter(i.engine for i in r.imported)
        groups = Counter(i.group for i in r.imported)
        used_cfgs = {c.tunnel.ssh.host for c in res.connections if c.tunnel.ssh}
        return {
            "corpus_30": len(res.connections) == 30 and not r.skipped,
            "corpus_motores": dict(engines) == {"mysql": 25, "postgresql": 4, "mariadb": 1},
            "corpus_grupos": dict(groups) == {"Local": 17, "Develop": 7, "Production": 6},
            "corpus_tunel": sum(i.has_tunnel for i in r.imported) == 13,
            "corpus_configs": len(used_cfgs) == 8,
            "corpus_ids": len({c.id for c in res.connections}) == 30,
            "corpus_remarks": r.remarks_count == 6,
            "corpus_postgres_db": all(
                (c.database == "postgres") == (c.engine.value == "postgresql")
                for c in res.connections
            ),
        }


def run(projects: int = PROJECTS) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    with synth.with_home(HOME):
        rng = random.Random(SEED)
        for i in range(projects):
            for k, v in _project_checks(i, rng).items():
                checks[f"proyecto{i}:{k}"] = v
        for name, which, fn, expect in MUTATIONS:
            checks[f"mutacion:{name}"] = _mutation_check(name, which, fn, expect)
        checks.update(_corpus_checks())
    failed = [k for k, v in checks.items() if not v]
    return {
        "total": len(checks),
        "passed": len(checks) - len(failed),
        "rate": (len(checks) - len(failed)) / len(checks),
        "threshold": THRESHOLD,
        "failed": failed,
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps({**report, "ts": datetime.now(UTC).isoformat()}, ensure_ascii=False) + "\n"
        )
    print(
        f"importer evals: {report['passed']}/{report['total']} (umbral {report['threshold']:.0%})"
    )
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= report["threshold"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
