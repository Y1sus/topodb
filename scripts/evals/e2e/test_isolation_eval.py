# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de aislamiento: ningún eval puede apuntar al HOME ni a las carpetas de tdb del usuario.
from __future__ import annotations

import os
from pathlib import Path

import pytest
from tdb_evals_plugin import REAL_HOME, USER_TDB_DIRS

pytestmark = pytest.mark.eval


def test_home_and_xdg_point_to_a_temporary_directory(_isolated_home: Path) -> None:
    assert Path(os.environ["HOME"]) == _isolated_home != REAL_HOME
    assert Path.home() == _isolated_home
    for var in ("XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        assert Path(os.environ[var]).is_relative_to(_isolated_home), var
    for var in ("TDB_DATA_DIR", "TDB_CONFIG_DIR"):
        assert Path(os.environ[var]).is_relative_to(_isolated_home), var


def test_tdb_default_paths_resolve_inside_the_temporary_home(_isolated_home: Path) -> None:
    pytest.importorskip("tdb_tui")
    from tdb_config.paths import default_config_dir
    from tdb_history.paths import default_path
    from tdb_tui.layout import state_dir

    for path in (state_dir(), default_config_dir(), default_path()):
        assert Path(path).is_relative_to(_isolated_home), path
        assert not any(Path(path).is_relative_to(real) for real in USER_TDB_DIRS), path
