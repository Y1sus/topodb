# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Aislamiento de la suite: HOME y XDG_* temporales, y guarda de que el HOME real no cambia.
from __future__ import annotations

import os
from pathlib import Path

import home_guard
from tdb_history import default_path
from tdb_tui.app import TdbApp
from tdb_tui.layout import state_dir


def test_el_home_real_no_cambia_durante_la_sesion(real_home_baseline):
    real, before = real_home_baseline
    assert home_guard.diff(before, home_guard.snapshot(real)) == []


def test_cada_prueba_ve_un_home_y_xdg_temporales(tmp_path):
    real = Path(real_home_of_session())
    home = Path.home()
    assert home != real and not str(home).startswith(str(real) + os.sep)
    for var in ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        value = Path(os.environ[var])
        assert value.is_absolute() and home in value.parents, var


def real_home_of_session() -> str:
    import pwd

    return pwd.getpwuid(os.getuid()).pw_dir


def test_las_rutas_por_defecto_de_la_tui_caen_bajo_el_home_temporal(tmp_path):
    home = Path.home()
    assert home in state_dir().parents
    assert home in default_path().parents
    app = TdbApp(config_path=tmp_path / "cfg", export_dir=tmp_path)  # sin state_dir inyectado
    assert home in app.state_dir.parents


def test_la_guarda_detecta_archivos_nuevos_cambiados_y_borrados(tmp_path):
    watched = (".local/state/tdb",)
    snap0 = home_guard.snapshot(tmp_path, watched, ())
    assert snap0 == {} and home_guard.diff(snap0, snap0) == []
    layout = tmp_path / ".local/state/tdb/layout.toml"
    layout.parent.mkdir(parents=True)
    layout.write_text("a", encoding="utf-8")
    snap1 = home_guard.snapshot(tmp_path, watched, ())
    assert any("apareció .local/state/tdb/layout.toml" in c for c in home_guard.diff(snap0, snap1))
    layout.write_text("bb", encoding="utf-8")
    assert any(
        "cambió" in c for c in home_guard.diff(snap1, home_guard.snapshot(tmp_path, watched, ()))
    )
    layout.unlink()
    assert any(
        "desapareció" in c
        for c in home_guard.diff(snap1, home_guard.snapshot(tmp_path, watched, ()))
    )


def test_la_guarda_solo_cambia_el_mtime_si_el_archivo_existente_se_toca(tmp_path):
    watched = (".local/state/tdb",)
    layout = tmp_path / ".local/state/tdb/layout.toml"
    layout.parent.mkdir(parents=True)
    layout.write_text("a", encoding="utf-8")
    before = home_guard.snapshot(tmp_path, watched, ())
    assert home_guard.diff(before, home_guard.snapshot(tmp_path, watched, ())) == []
    os.utime(layout, ns=(1, 1))
    assert home_guard.diff(before, home_guard.snapshot(tmp_path, watched, ())) != []


def test_la_guarda_ignora_el_contenido_del_historial_real_pero_no_su_aparicion(tmp_path):
    hist = tmp_path / ".local/share/tdb/history.sqlite"
    hist.parent.mkdir(parents=True)
    hist.write_text("a", encoding="utf-8")
    before = home_guard.snapshot(tmp_path)
    hist.write_text("crecio", encoding="utf-8")  # un tdb real escribiendo a la vez
    (hist.parent / "history.sqlite-wal").write_text("x", encoding="utf-8")
    assert home_guard.diff(before, home_guard.snapshot(tmp_path)) == []
    (hist.parent / "otro.sqlite").write_text("n", encoding="utf-8")
    assert any("apareció" in c for c in home_guard.diff(before, home_guard.snapshot(tmp_path)))
