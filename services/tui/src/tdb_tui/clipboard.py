# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Portapapeles: tmux load-buffer -w bajo tmux (OSC 52 de la app no llega) u OSC 52 de Textual.
from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

TMUX_ARGV = ("tmux", "load-buffer", "-w", "-")
TIMEOUT = 2.0


@dataclass(frozen=True)
class CopyResult:
    ok: bool
    method: str
    detail: str = ""


class Clipboard:
    """Copia texto al portapapeles del sistema y recuerda el último para pegar dentro de la app."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        runner: Callable[..., Any] = subprocess.run,
    ) -> None:
        self._env = os.environ if env is None else env
        self._runner = runner
        self.text = ""

    @property
    def in_tmux(self) -> bool:
        return bool(self._env.get("TMUX"))

    def copy(self, text: str, osc52: Callable[[str], None]) -> CopyResult:
        """Bloqueante (hasta TIMEOUT): llamar desde un worker. `osc52` es App.copy_to_clipboard."""
        self.text = text
        if not self.in_tmux:
            return self._osc52(text, osc52)
        try:
            proc = self._runner(
                list(TMUX_ARGV),
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=TIMEOUT,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return self._osc52(text, osc52, f"tmux no disponible ({type(exc).__name__})")
        if proc.returncode != 0:
            return self._osc52(text, osc52, f"tmux salió con código {proc.returncode}")
        return CopyResult(True, "tmux")

    def _osc52(self, text: str, osc52: Callable[[str], None], why: str = "") -> CopyResult:
        try:
            osc52(text)
        except Exception as exc:  # noqa: BLE001
            return CopyResult(
                False, "osc52", f"{why}; OSC 52 falló: {type(exc).__name__}".strip("; ")
            )
        return CopyResult(True, "osc52", why)
