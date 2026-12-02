# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Sabotaje controlado: rompe el servicio de a una cosa y verifica que pruebas y eval fallan.
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
SRC = HERE.parent / "src" / "tdb_history"
REPO = HERE.parents[2]

# nombre: (archivo, texto original, texto saboteado[, (original, saboteado) adicionales])
SABOTAGES = {
    "no_redactar_identified": (
        "redact.py",
        '_TRIGGER_RE = re.compile(_CORE + r"|identified|crypt", re.I)',
        '_TRIGGER_RE = re.compile(_CORE + r"|crypt", re.I)',
    ),
    "query_cruda_a_match": (
        "query.py",
        "            params.append(match)",
        "            params[-0:] = params\n            params.append(query)",
    ),
    "ignorar_filtro_ambiente": (
        "query.py",
        '        clauses.append("e.environment = ?")\n        params.append(environment)',
        "        pass",
    ),
    "error_con_texto_original": (
        "store.py",
        "        redacted = entry.redacted or text != clean_text or err_changed",
        "        error = entry.error\n"
        "        redacted = entry.redacted or text != clean_text or err_changed",
    ),
    "orden_ascendente": (
        "store.py",
        'order = " ORDER BY e.ts_key DESC, e.id DESC LIMIT ? OFFSET ?"',
        'order = " ORDER BY e.ts_key ASC, e.id ASC LIMIT ? OFFSET ?"',
    ),
    "ts_lexicografico_crudo": (
        "query.py",
        "    m = TS_PARTS_RE.match(ts)\n    if not m:\n        return ts",
        "    return ts\n    m = TS_PARTS_RE.match(ts)\n    if not m:\n        return ts",
    ),
    "permisos_laxos": (
        "store.py",
        "            os.chmod(self._path, 0o600)\n        except OSError as exc:",
        "        except OSError as exc:",
        (
            "                if p.exists() and (p.stat().st_mode & 0o777) != 0o600:",
            "                if False:",
        ),
    ),
    "sin_revision_anidada": (
        "redact.py",
        "                hides = trig and self.nested(s, a, b)",
        "                hides = False",
    ),
    "limpieza_sin_reindexar": (
        "reredact.py",
        """        conn.execute("INSERT INTO entries_fts(entries_fts) VALUES ('rebuild')")""",
        "        pass",
    ),
    "no_redactar_urls": (
        "redact.py",
        "    text = _redact_urls(text, secrets)",
        "    pass",
    ),
}


def _run(cmd: list[str]) -> bool:
    r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=180, check=False)  # noqa: S603
    return r.returncode == 0


def main() -> int:
    only = set(sys.argv[1:])
    bad = 0
    for name, spec in SABOTAGES.items():
        fname, old, new = spec[:3]
        extra = spec[3:]
        if only and name not in only:
            continue
        path = SRC / fname
        original = path.read_text(encoding="utf-8")
        if original.count(old) != 1:
            print(f"{name}: parche no aplica ({original.count(old)} coincidencias)")
            bad += 1
            continue
        with tempfile.TemporaryDirectory() as tmp:
            backup = Path(tmp) / fname
            backup.write_text(original, encoding="utf-8")
            try:
                broken = original.replace(old, new)
                for o2, n2 in extra:
                    broken = broken.replace(o2, n2)
                path.write_text(broken, encoding="utf-8")
                tests_ok = _run(["uv", "run", "pytest", "services/history", "-q", "-n", "8", "-x"])
                code = (
                    "import importlib.util as u;"
                    "s=u.spec_from_file_location('e','services/history/evals/run_evals.py');"
                    "m=u.module_from_spec(s);s.loader.exec_module(m);"
                    "import sys;sys.exit(0 if m.run()['failed']==[] else 1)"
                )
                eval_ok = _run(["uv", "run", "python", "-c", code])
            finally:
                path.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
        status = "OK (detectado)" if not tests_ok and not eval_ok else "NO DETECTADO"
        print(
            f"{name}: pruebas {'verdes' if tests_ok else 'fallan'}, "
            f"eval {'verde' if eval_ok else 'falla'} -> {status}"
        )
        if tests_ok or eval_ok:
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
