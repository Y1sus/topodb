# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Oráculo real: ejecuta secuencias de teclas en `nvim --headless` y devuelve texto y cursor.
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NVIM = shutil.which("nvim") or "nvim"
TIMEOUT_BIN = shutil.which("timeout") or "timeout"
TIMEOUT = 10

LUA = r"""
local spec = vim.json.decode(table.concat(vim.fn.readfile(vim.env.VIMEDIT_CASE), "\n"))
vim.o.shiftwidth = 4
vim.o.expandtab = true
vim.o.formatoptions = 'tcq'
vim.o.more = false
vim.o.undolevels = -1
vim.api.nvim_buf_set_lines(0, 0, -1, false, spec.lines)
vim.o.undolevels = 1000
vim.api.nvim_win_set_cursor(0, {spec.cursor[1] + 1, spec.cursor[2]})
local errors = {}
local stopped = false
for _, tok in ipairs(spec.tokens) do
  if tok == "q" and vim.fn.reg_recording() == "" then
    stopped = true
    break
  end
  local ok, err = pcall(vim.api.nvim_feedkeys,
    vim.api.nvim_replace_termcodes(tok, true, true, true), "xt!", false)
  if not ok then table.insert(errors, tostring(err)) end
end
local mode0 = vim.api.nvim_get_mode().mode
if mode0 ~= "n" then
  local esc = vim.api.nvim_replace_termcodes("<Esc><Esc>", true, true, true)
  pcall(vim.api.nvim_feedkeys, esc, "xt", false)
end
local regs = {}
for _, r in ipairs({'"', "0", "1", "2", "-", "a", "b", "c"}) do
  local v = vim.fn.getreg(r)
  v = v:gsub("\128\253.", "")  -- nvim mete eventos internos en la grabación tras un error
  if v ~= "" then regs[r] = v end
end
local c = vim.api.nvim_win_get_cursor(0)
local res = {
  lines = vim.api.nvim_buf_get_lines(0, 0, -1, false),
  cursor = {c[1] - 1, c[2]},
  mode = mode0,
  stopped = stopped,
  regs = regs,
  errors = errors,
}
vim.fn.writefile({vim.json.encode(res)}, vim.env.VIMEDIT_OUT)
os.exit(0)
"""

_NAMES = {
    "escape": "<Esc>",
    "enter": "<CR>",
    "backspace": "<BS>",
    "tab": "<Tab>",
    "left": "<Left>",
    "right": "<Right>",
    "up": "<Up>",
    "down": "<Down>",
    "<": "<lt>",
    "space": " ",
}


def to_vim(key: str) -> str:
    if key in _NAMES:
        return _NAMES[key]
    if key.startswith("ctrl+"):
        return f"<C-{key[5:]}>"
    return key


def run_case(text: str, cursor: tuple[int, int], tokens: list[list[str]], workdir: Path) -> dict:
    """Ejecuta los tokens (cada uno, una llamada a feedkeys) y devuelve el estado final."""
    workdir.mkdir(parents=True, exist_ok=True)
    fd, case_path = tempfile.mkstemp(dir=workdir, suffix=".json")
    os.close(fd)
    out_path = case_path + ".out"
    lua_path = case_path + ".lua"
    spec = {
        "lines": text.split("\n"),
        "cursor": list(cursor),
        "tokens": ["".join(to_vim(k) for k in tok) for tok in tokens],
    }
    Path(case_path).write_text(json.dumps(spec), encoding="utf-8")
    Path(lua_path).write_text(LUA, encoding="utf-8")
    env = {**os.environ, "VIMEDIT_CASE": case_path, "VIMEDIT_OUT": out_path, "LANG": "C"}
    env.pop("LC_ALL", None)
    env["LC_MESSAGES"] = "C"
    try:
        subprocess.run(  # noqa: S603
            [
                TIMEOUT_BIN,
                str(TIMEOUT),
                NVIM,
                "--headless",
                "-u",
                "NONE",
                "-i",
                "NONE",
                "-n",
                "-S",
                lua_path,
            ],  # fmt: skip
            env=env,
            capture_output=True,
            timeout=TIMEOUT + 5,
            check=False,
        )
        raw = Path(out_path).read_text(encoding="utf-8", errors="replace")
        res = json.loads(raw)
        # El texto es ASCII: un byte raro es un evento interno de nvim pegado por una macro.
        if any("\ufffd" in line for line in res.get("lines", [])):
            res = {"failed": True}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        res = {"failed": True}
    finally:
        for p in (case_path, out_path, lua_path):
            Path(p).unlink(missing_ok=True)
    if "lines" in res:
        res["text"] = "\n".join(res["lines"])
    return res


def run_many(cases: list[dict], workdir: Path, workers: int = 8) -> list[dict]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(
            pool.map(lambda c: run_case(c["text"], tuple(c["cursor"]), c["tokens"], workdir), cases)
        )
