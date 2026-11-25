#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Instalación limpia: construye el wheel, lo instala en un venv vacío y comprueba los comandos.
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
uv build --wheel --out-dir "$work/dist" "$repo" >/dev/null
uv venv --quiet --python "${TDB_PYTHON:-3.14}" "$work/venv"
uv pip install --quiet --python "$work/venv/bin/python" "$work"/dist/topodb-*.whl
cd "$work" # fuera del repo: nada de rutas hermanas
export HOME="$work/home" XDG_CONFIG_HOME="$work/home/.config" XDG_DATA_HOME="$work/home/.local/share"
mkdir -p "$HOME"
"$work/venv/bin/topodb" --help | grep -q config-dir
"$work/venv/bin/topodb-import" --help | grep -q idea-dir
"$work/venv/bin/python" -I - <<'PY'
import asyncio, importlib, pathlib, sys
mods = "contracts completion config driver export guard history importer mongoparse schemadiff secrets session sqlparse tui tunnel".split()
for m in mods:
    mod = importlib.import_module(f"tdb_{m}")
    assert "site-packages" in mod.__file__, mod.__file__
from tdb_tui.app import TdbApp

async def go():
    cfg = pathlib.Path("cfg"); cfg.mkdir()
    app = TdbApp(config_path=cfg, export_dir=pathlib.Path("exp"))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.is_running
asyncio.run(go())
print("ok", sys.version.split()[0])
PY
echo "instalación limpia: OK"
