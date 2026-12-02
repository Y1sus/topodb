# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Redacción de credenciales en sentencias y errores antes de guardarlos. Falla cerrado.
from __future__ import annotations

import re
import unicodedata

MASK = "'***'"
WINDOW = 40
MAX_DEPTH = 2
SCRUB_MAX = 512

_CORE = (
    r"pass(?:word|wd|phrase)|pwd|secret|token|api[_-]?key|credential|private[_-]?key"
    r"|access[_-]?key|bearer"
)
_TRIGGER_RE = re.compile(_CORE + r"|identified|crypt", re.I)
_CORE_RE = re.compile(_CORE, re.I)
_RUN_RE = re.compile(r"\w*+")
_VALUE_TAIL_RE = re.compile(r"\w*+\W+\w")
_KV_TAIL_RE = re.compile(
    r"\w*+(?P<sep>\s*[:=]\s*)(?P<v>\"[^\"]*\"|'[^']*'|[^\s,;)\]}]+)",
)
_URL_START_RE = re.compile(r"(?<![A-Za-z0-9+.\-])[A-Za-z][A-Za-z0-9+.\-]*://")
_URL_CHUNK_END_RE = re.compile(r"[\s'\"]")
URL_CHUNK_MAX = 4096
_WORD_RE = re.compile(r"[^\W\d][\w$]*")
_NUM_RE = re.compile(r"\d[\w.]*")
_DOLLAR_RE = re.compile(r"\$(?:[^\W\d]\w*)?\$")
_WS_RE = re.compile(r"\s+")
_EXEC_RE = re.compile(r"/\*M?!\d*", re.I)
_QUOTED = {
    ("'", True): re.compile(r"(?:[^'\\]++|\\.|'')*+'", re.S),
    ("'", False): re.compile(r"(?:[^']++|'')*+'", re.S),
    ('"', True): re.compile(r'(?:[^"\\]++|\\.|"")*+"', re.S),
    ('"', False): re.compile(r'(?:[^"]++|"")*+"', re.S),
    ("`", False): re.compile(r"(?:[^`]++|``)*+`", re.S),
}
_OPS_CMP = frozenset("=<>!:")

Span = tuple[int, int, str]
Token = tuple[str, int, int, int, int]
Cache = dict[tuple[str, int], list[str]]


def _has_value(content: str) -> bool:
    run_end = -1
    for m in _CORE_RE.finditer(content):
        if m.end() <= run_end:
            continue
        if _VALUE_TAIL_RE.match(content, m.end()):
            return True
        run_end = _RUN_RE.match(content, m.end()).end()  # type: ignore[union-attr]
    return False


def _redact_urls(text: str, secrets: list[str]) -> str:
    parts: list[str] = []
    pos = 0
    for m in _URL_START_RE.finditer(text):
        start = m.end()
        if start < pos:
            continue
        stop = _URL_CHUNK_END_RE.search(text, start, start + URL_CHUNK_MAX)
        end = stop.start() if stop else min(len(text), start + URL_CHUNK_MAX)
        at = text.rfind("@", start, end)
        colon = text.find(":", start, end)
        if at == -1 or colon == -1 or colon > at:
            continue
        user = text[start:colon]
        if "/" in user or "@" in user:
            continue
        pw = text[colon + 1 : at]
        if not pw or pw == "***":
            continue
        secrets.append(pw)
        parts.append(text[pos : colon + 1])
        parts.append("***")
        pos = at
    if not parts:
        return text
    parts.append(text[pos:])
    return "".join(parts)


def _norm(s: str) -> str:
    return s if s.isascii() else unicodedata.normalize("NFKC", s)


def _lex(text: str, lo: int, hi: int, pg: bool) -> list[Token]:
    toks: list[Token] = []
    i = lo
    while i < hi:
        c = text[i]
        if c.isspace():
            m = _WS_RE.match(text, i, hi)
            e = m.end() if m else i + 1
            toks.append(("ws", i, e, i, e))
        elif c in "'\"`":
            if c == "`":
                bs = False
            elif not pg:
                bs = True
            else:
                bs = c == "'" and i > lo and text[i - 1] in "eE" and _word_start(text, i - 1)
            m = _QUOTED[(c, bs)].match(text, i + 1, hi)
            if m:
                toks.append(("bq" if c == "`" else "str", i, m.end(), i + 1, m.end() - 1))
            else:
                toks.append(("bq" if c == "`" else "str", i, hi, i + 1, hi))
            i = toks[-1][2]
            continue
        elif c == "$" and (m := _DOLLAR_RE.match(text, i, hi)):
            tag = m.group()
            idx = text.find(tag, m.end(), hi)
            if idx == -1:
                toks.append(("str", i, hi, m.end(), hi))
            else:
                toks.append(("str", i, idx + len(tag), m.end(), idx))
            i = toks[-1][2]
            continue
        elif c == "/" and not pg and (m := _EXEC_RE.match(text, i, hi)):
            toks.append(("ws", i, m.end(), i, m.end()))
            i = m.end()
            continue
        elif c == "/" and text.startswith("/*", i, hi):
            idx = text.find("*/", i + 2, hi)
            if idx == -1:
                toks.append(("comment", i, hi, i + 2, hi))
            else:
                toks.append(("comment", i, idx + 2, i + 2, idx))
            i = toks[-1][2]
            continue
        elif (c == "-" and text.startswith("--", i, hi) and (pg or _dash_comment(text, i, hi))) or (
            c == "#" and not pg
        ):
            skip = 2 if c == "-" else 1
            idx = text.find("\n", i, hi)
            e = hi if idx == -1 else idx
            toks.append(("comment", i, e, min(i + skip, e), e))
            i = e
            continue
        elif m := _WORD_RE.match(text, i, hi):
            toks.append(("word", i, m.end(), i, m.end()))
            i = m.end()
            continue
        elif c.isdigit() and (m := _NUM_RE.match(text, i, hi)):
            toks.append(("num", i, m.end(), i, m.end()))
            i = m.end()
            continue
        else:
            toks.append(("op", i, i + 1, i, i + 1))
            i += 1
            continue
        i = toks[-1][2]
    return toks


def _word_start(text: str, k: int) -> bool:
    return k == 0 or not (text[k - 1].isalnum() or text[k - 1] in "_$")


def _dash_comment(text: str, i: int, hi: int) -> bool:
    return i + 2 >= hi or text[i + 2].isspace() or ord(text[i + 2]) < 32


class _Scan:
    def __init__(self, text: str, level: int, cache: Cache) -> None:
        self.text = text
        self.level = level
        self.cache = cache
        self.spans: list[Span] = []
        self.secrets: list[str] = []
        self.inner: list[str] = []

    def mask(self, s: int, e: int, a: int, b: int) -> None:
        self.spans.append((s, e, MASK))
        self.secrets.append(self.text[a:b])

    def nested(self, s: int, a: int, b: int) -> bool:
        """Revisa el SQL que viaja dentro de un literal; True si hay que taparlo entero."""
        if self.level >= MAX_DEPTH:
            return True
        raw = self.text[a:b]
        q = self.text[s]
        # Con y sin escapes de barra: en PostgreSQL la barra es parte de la clave.
        variants = (raw,) if q == "$" else (_unescape(raw), raw.replace(q + q, q))
        found: list[str] = []
        for inner in dict.fromkeys(variants):
            key = (inner, self.level + 1)
            if key not in self.cache:
                self.cache[key] = _redact(inner, False, self.level + 1, self.cache)[1]
            found += self.cache[key]
        self.inner += found
        return bool(found)

    def kv(self, lo: int, hi: int) -> None:
        run_end = -1
        for m in _CORE_RE.finditer(self.text, lo, hi):
            if m.end() <= run_end:
                continue
            r = _KV_TAIL_RE.match(self.text, m.end(), hi)
            if r is None:
                run_end = _RUN_RE.match(self.text, m.end(), hi).end()  # type: ignore[union-attr]
                continue
            run_end = r.end()
            v = r.group("v")
            if v in ("***", MASK):
                continue
            quoted = v[0] in "'\""
            self.spans.append((r.start("v"), r.end("v"), MASK if quoted else "***"))
            self.secrets.append(v[1:-1] if quoted else v)

    def run(self, lo: int, hi: int, pg: bool, depth: int = 0, armed: int = -1) -> int:
        text = self.text
        remaining = armed
        sticky = False
        ident = False
        first = ""
        sig: list[Token] = []
        for tok in _lex(text, lo, hi, pg):
            kind, s, e, a, b = tok
            if kind == "ws":
                continue
            if kind == "comment":
                self.kv(a, b)
                if depth < MAX_DEPTH:
                    remaining = max(remaining, self.run(a, b, pg, depth + 1, remaining))
                continue
            size = e - s
            trig = False
            if kind == "str":
                content = _norm(text[a:b])
                trig = bool(_TRIGGER_RE.search(content))
                hides = trig and self.nested(s, a, b)
                if hides or sticky or remaining >= 0 or _has_value(content):
                    self.mask(s, e, a, b)
                    remaining = WINDOW
                    sig.append(tok)
                    continue
            elif kind in ("word", "bq"):
                trig = bool(_TRIGGER_RE.search(_norm(text[a:b])))
                if kind == "word":
                    low = text[s:e].lower()
                    first = first or low
                    if "identified" in low:
                        ident = True
                    elif ident and low in ("by", "as", "using"):
                        trig = True
                if trig and kind == "word":
                    self._mask_compared(sig)
                    if first in ("insert", "replace", "upsert", "copy"):
                        sticky = True
            elif kind == "op" and text[s] == ";":
                remaining, sticky, ident, first = -1, False, False, ""
                sig.clear()
                continue
            sig.append(tok)
            if trig:
                remaining = WINDOW
            elif remaining >= 0:
                remaining = max(-1, remaining - size)
        return remaining

    def _mask_compared(self, sig: list[Token]) -> None:
        j = len(sig) - 1
        while j >= 0 and sig[j][0] == "op" and self.text[sig[j][1]] in _OPS_CMP:
            j -= 1
        if 0 <= j < len(sig) - 1 and sig[j][0] == "str":
            _, s, e, a, b = sig[j]
            self.mask(s, e, a, b)


def _merge(spans: list[Span]) -> list[Span]:
    out: list[Span] = []
    for s, e, r in sorted(spans, key=lambda x: (x[0], -x[1])):
        if out and s < out[-1][1]:
            ps, pe, pr = out[-1]
            same = ps == s and pe == e and pr == r
            out[-1] = (ps, max(pe, e), r if same else MASK)
        else:
            out.append((s, e, r))
    return out


def _apply(text: str, spans: list[Span]) -> str:
    parts: list[str] = []
    pos = 0
    for s, e, r in _merge(spans):
        parts.append(text[pos:s])
        parts.append(r)
        pos = e
    parts.append(text[pos:])
    return "".join(parts)


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", r"\1", s.replace("''", "'").replace('""', '"'), flags=re.S)


def redact_text(text: str, *, free_text: bool = False) -> tuple[str, list[str]]:
    return _redact(text, free_text, 0, {})


def _redact(text: str, free_text: bool, level: int, cache: Cache) -> tuple[str, list[str]]:
    if not text:
        return text, []
    probe = _norm(text)
    if "://" not in probe and not _TRIGGER_RE.search(probe):
        return text, []
    secrets: list[str] = []

    text = _redact_urls(text, secrets)
    sc = _Scan(text, level, cache)
    for pg in (False, True):
        sc.run(0, len(text), pg)
    if free_text:
        sc.kv(0, len(text))
    out = _apply(text, sc.spans)
    for sec in sc.secrets:
        secrets.append(sec)
        if (dec := _unescape(sec)) != sec:
            secrets.append(dec)
    secrets += dict.fromkeys(sc.inner)
    return out, secrets


def redact_statement(text: str) -> tuple[str, bool]:
    out, _ = redact_text(text)
    return out, out != text


def scrub(text: str, secrets: list[str]) -> str:
    uniq = sorted({s for s in secrets if len(s) >= 4}, key=len, reverse=True)
    for sec in uniq[:SCRUB_MAX]:
        text = text.replace(sec, "***")
    return text


def redact_error(error: str | None, secrets: list[str]) -> tuple[str | None, bool]:
    if not error:
        return error, False
    out, own = redact_text(scrub(error, secrets), free_text=True)
    out = scrub(out, own)
    return out, out != error
