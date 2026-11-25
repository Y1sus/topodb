# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Localizador determinístico de la línea de un campo dentro del texto TOML.
from __future__ import annotations

import re

_KEY_PART = r"""(?:[A-Za-z0-9_-]+|"(?:[^"\\]|\\.)*"|'[^']*')"""
_KEY_PART_RE = re.compile(_KEY_PART)
_KV_RE = re.compile(rf"^\s*({_KEY_PART}(?:\s*\.\s*{_KEY_PART})*)\s*=(.*)$")
_AOT_RE = re.compile(r"^\s*\[\[(.*?)\]\]\s*(?:#.*)?$")
_TABLE_RE = re.compile(r"^\s*\[(?!\[)(.*?)\]\s*(?:#.*)?$")
_SEGMENT_RE = re.compile(r"([^.\[\]]+)|\[(\d+)\]")

Key = tuple[str, ...]


def _parts(raw: str) -> Key:
    return tuple(p[1:-1] if p[:1] in "\"'" else p for p in _KEY_PART_RE.findall(raw))


def _skip_basic(s: str, i: int) -> int:
    i += 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
        elif s[i] == '"':
            return i + 1
        else:
            i += 1
    return len(s)


def _advance(s: str, ml: str | None, depth: int) -> tuple[str | None, int]:
    """Recorre el valor de una línea; devuelve (delimitador multilínea abierto, profundidad)."""
    i, n = 0, len(s)
    while i < n:
        if ml:
            j = s.find(ml, i)
            if j < 0:
                return ml, depth
            if ml == '"""' and (len(s[:j]) - len(s[:j].rstrip("\\"))) % 2 == 1:
                i = j + 1
                continue
            i, ml = j + 3, None
            continue
        c = s[i]
        if c == "#":
            break
        if s.startswith('"""', i) or s.startswith("'''", i):
            ml = s[i : i + 3]
            i += 3
        elif c == '"':
            i = _skip_basic(s, i)
        elif c == "'":
            j = s.find("'", i + 1)
            i = n if j < 0 else j + 1
        else:
            depth += (c in "[{") - (c in "]}")
            i += 1
    return ml, depth


def _events(text: str) -> list[tuple[int, str, Key]]:
    """Cabeceras ('aot', 'table') y asignaciones ('kv') con su línea (base 1)."""
    out: list[tuple[int, str, Key]] = []
    ml: str | None = None
    depth = 0
    for no, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip("\r")
        if ml or depth > 0:
            ml, depth = _advance(line, ml, depth)
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if m := _AOT_RE.match(line):
            out.append((no, "aot", _parts(m.group(1))))
        elif m := _TABLE_RE.match(line):
            out.append((no, "table", _parts(m.group(1))))
        elif m := _KV_RE.match(line):
            out.append((no, "kv", _parts(m.group(1))))
            ml, depth = _advance(m.group(2), None, 0)
    return out


def _segments(path: str) -> list[str | int]:
    return [int(b) if b else a for a, b in _SEGMENT_RE.findall(path)]


def _related(a: Key, b: Key) -> int:
    k = min(len(a), len(b))
    return k if a[:k] == b[:k] else 0


def locate(text: str, path: str) -> int | None:
    """Línea (base 1) del campo `path` (ej. `connections[3].tunnel.ssh.port`), o None.

    Mejor esfuerzo: si la clave no existe devuelve la línea del prefijo más largo
    que sí existe (tabla `[[connections]]` n-ésima como último recurso).
    """
    segs = _segments(path)
    if not segs:
        return None
    events = _events(text)
    if len(segs) >= 2 and isinstance(segs[1], int) and isinstance(segs[0], str):
        found = _locate_item(events, segs[0], segs[1], tuple(str(s) for s in segs[2:]))
        if found is None:
            found = _locate_inline(text, events, segs[0], segs[1])
        if found is not None:
            return found
        segs = segs[:1]
    return _locate_root(events, tuple(str(s) for s in segs if not isinstance(s, int)))


def _locate_item(events: list[tuple[int, str, Key]], name: str, idx: int, rest: Key) -> int | None:
    seen = -1
    inside = False
    prefix: Key = ()
    head = None
    best, best_line = 0, None
    for no, kind, key in events:
        if kind == "aot" and key == (name,):
            seen += 1
            if seen > idx:
                break
            inside, prefix = seen == idx, ()
            if inside:
                head = no
            continue
        if kind in ("aot", "table"):
            inside = inside and key[:1] == (name,) and kind == "table"
            prefix = key[1:] if inside else ()
            if inside and (k := _related(prefix, rest)) > best:
                best, best_line = k, no
        elif inside and (k := _related((*prefix, *key), rest)) > best:
            best, best_line = k, no
    return best_line if best_line is not None else head


def _locate_root(events: list[tuple[int, str, Key]], rest: Key) -> int | None:
    prefix: Key = ()
    best, best_line = 0, None
    for no, kind, key in events:
        full = key if kind != "kv" else (*prefix, *key)
        if kind != "kv":
            prefix = key
        if (k := _related(full, rest)) > best:
            best, best_line = k, no
    return best_line


def locate_key(text: str, parts: Key) -> int | None:
    """Como `locate` pero con la ruta ya separada, para claves que contienen puntos o corchetes."""
    return _locate_root(_events(text), parts) if parts else None


def _locate_inline(
    text: str, events: list[tuple[int, str, Key]], name: str, idx: int
) -> int | None:
    """Línea del `idx`-ésimo `{...}` de un arreglo de tablas en línea (`name = [ {...}, ... ]`)."""
    start = None
    for no, kind, key in events:
        if kind != "kv":
            break
        if key == (name,):
            start = no
            break
    if start is None:
        return None
    lines = text.split("\n")
    first = lines[start - 1]
    value = first[first.index("=") + 1 :]
    depth = count = 0
    ml: str | None = None
    no = start
    while True:
        i, n = 0, len(value)
        while i < n:
            if ml:
                j = value.find(ml, i)
                if j < 0:
                    break
                i, ml = j + 3, None
                continue
            c = value[i]
            if c == "#":
                break
            if value.startswith('"""', i) or value.startswith("'''", i):
                ml = value[i : i + 3]
                i += 3
            elif c == '"':
                i = _skip_basic(value, i)
            elif c == "'":
                j = value.find("'", i + 1)
                i = n if j < 0 else j + 1
            else:
                if c == "{" and depth == 1:
                    if count == idx:
                        return no
                    count += 1
                depth += (c in "[{") - (c in "]}")
                if c in "]}" and depth <= 0:
                    return None
                i += 1
        no += 1
        if no > len(lines):
            return None
        value = lines[no - 1].rstrip("\r")
