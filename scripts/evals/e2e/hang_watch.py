# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Vigilante en un hilo aparte: si una prueba deja de avanzar, vuelca estado, tareas y pilas.
from __future__ import annotations

import asyncio
import faulthandler
import io
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

DUMP_DIR_VAR = "TDB_EVAL_HANG_DIR"


def thread_stacks() -> str:
    with tempfile.TemporaryFile("w+", encoding="utf-8") as fh:
        faulthandler.dump_traceback(file=fh, all_threads=True)
        fh.seek(0)
        return fh.read()


def await_chain(task: asyncio.Task) -> list[str]:
    """Toda la cadena de `await` de la tarea; `print_stack` solo muestra el marco exterior."""
    chain: list[str] = []
    awaited: object = task.get_coro()
    while awaited is not None:
        frame = getattr(awaited, "cr_frame", None) or getattr(awaited, "gi_frame", None)
        if frame is None:
            chain.append(f"espera: {awaited!r}"[:200])
            break
        code = frame.f_code
        chain.append(f"{code.co_filename}:{frame.f_lineno} {code.co_qualname}")
        nxt = getattr(awaited, "cr_await", None)
        awaited = nxt if nxt is not None else getattr(awaited, "gi_yieldfrom", None)
    return chain


def task_stacks(loop: asyncio.AbstractEventLoop | None) -> str:
    """Se lee desde otro hilo: es diagnóstico, y un fallo al leer no tapa el resto del volcado."""
    if loop is None:
        return "sin bucle de eventos\n"
    out = io.StringIO()
    try:
        for task in asyncio.all_tasks(loop):
            out.write(f"tarea {task.get_name()}\n")
            out.writelines(f"    {step}\n" for step in await_chain(task))
    except RuntimeError as exc:
        out.write(f"no se pudieron leer las tareas: {exc}\n")
    return out.getvalue()


class HangWatch:
    """`beat()` marca avance; pasados `budget` segundos sin él se vuelca una vez por atasco."""

    def __init__(self, name: str, budget: float, directory: Path | None = None) -> None:
        self.name = name
        self.budget = budget
        base = directory or Path(os.environ.get(DUMP_DIR_VAR) or tempfile.gettempdir())
        self.path = base / f"hang-{name}.txt"
        self.describe: Callable[[], str] = lambda: "tui sin abrir\n"
        self.loop: asyncio.AbstractEventLoop | None = None
        self.dumps = 0
        self.phase = "inicio"
        self._last = time.monotonic()
        self._stalled = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hang-watch", daemon=True)

    def beat(self, phase: str | None = None) -> None:
        if phase is not None:
            self.phase = phase
        self._last = time.monotonic()
        self._stalled = False

    def dump(self, reason: str) -> str:
        try:
            state = self.describe()
        except Exception as exc:  # noqa: BLE001
            state = f"no se pudo describir el estado: {exc!r}\n"
        text = (
            f"=== {self.name}: {reason} (fase: {self.phase}) ===\n{state}"
            f"--- tareas ---\n{task_stacks(self.loop)}--- hilos ---\n{thread_stacks()}"
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(text)
        print(text, file=sys.__stderr__, flush=True)
        self.dumps += 1
        return text

    def _run(self) -> None:
        step = min(1.0, self.budget / 4)
        while not self._stop.wait(step):
            idle = time.monotonic() - self._last
            if idle >= self.budget and not self._stalled:
                self._stalled = True
                self.dump(f"sin avance en {idle:.0f} s")

    def __enter__(self) -> HangWatch:
        self.beat()
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(5.0)
