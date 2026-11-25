# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Escáner léxico mínimo: corta el script en sentencias respetando strings, comentarios y regex.
from __future__ import annotations

NEWLINES = "\n\r  "
_CONT_END = frozenset(".,([{:=+-*/%&|^<>!?~")
_CONT_START = frozenset(".([")
_REGEX_AFTER = frozenset("(,:[{=!&|?+-*%<>~^")


def scan_string(text: str, i: int) -> tuple[int, bool]:
    """Desde la comilla en `i`: (índice tras el cierre, True) o (fin de línea, False)."""
    quote = text[i]
    n = len(text)
    j = i + 1
    while j < n:
        c = text[j]
        if c == "\\":
            j += 3 if text.startswith("\r\n", j + 1) else 2
        elif c == quote:
            return j + 1, True
        elif c in "\n\r":
            return j, False
        else:
            j += 1
    return n, False


def scan_template(text: str, i: int) -> int:
    n = len(text)
    j = i + 1
    while j < n:
        if text[j] == "\\":
            j += 2
        elif text[j] == "`":
            return j + 1
        else:
            j += 1
    return n


def scan_line_comment(text: str, i: int) -> int:
    j = i
    n = len(text)
    while j < n and text[j] not in NEWLINES:
        j += 1
    return j


def scan_block_comment(text: str, i: int) -> int:
    j = text.find("*/", i + 2)
    return len(text) if j < 0 else j + 2


def scan_regex(text: str, i: int) -> int | None:
    """Fin de un literal `/../flags` que empieza en `i`, o None si no es un regex en esta línea."""
    n = len(text)
    j = i + 1
    in_class = False
    while j < n:
        c = text[j]
        if c in NEWLINES:
            return None
        if c == "\\":
            j += 2
            continue
        if c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "/" and not in_class:
            j += 1
            while j < n and text[j].isalpha():
                j += 1
            return j
        j += 1
    return None


def _next_significant(text: str, i: int) -> tuple[int, str]:
    """Posición y carácter del siguiente no blanco ni comentario (para continuar con `.`)."""
    n = len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i):
            i = scan_line_comment(text, i)
        elif text.startswith("/*", i):
            i = scan_block_comment(text, i)
        else:
            return i, c
    return n, ""


def split_script(text: str) -> list[tuple[int, int]]:
    """Rangos (start, end) de cada sentencia: corta en `;` o salto de línea a profundidad 0.

    Una línea que sigue con `.`, `(` o `[` (o que acaba en `.`, `,`, operador...) continúa la
    sentencia. Los rangos van en orden, sin solaparse, sin blancos en los bordes; los comentarios
    iniciales y finales quedan dentro. Segmentos solo de comentarios se omiten.
    """
    n = len(text)
    out: list[tuple[int, int]] = []
    start = -1
    end = 0
    has_sig = False
    depth = 0
    last = ""
    look_to, look_char = -1, ""
    i = 0
    while i < n:
        c = text[i]
        if c in NEWLINES:
            if has_sig and depth == 0 and last not in _CONT_END:
                if i >= look_to:
                    look_to, look_char = _next_significant(text, i)
                if look_char not in _CONT_START:
                    out.append((start, end))
                    start, has_sig, last = -1, False, ""
            i += 1
            continue
        if c.isspace():
            i += 1
            continue
        if c == ";" and depth == 0:
            if has_sig:
                out.append((start, end))
            start, has_sig, last = -1, False, ""
            i += 1
            continue
        if start < 0:
            start = i
        if c == "/" and text.startswith("//", i):
            i = end = scan_line_comment(text, i)
            continue
        if c == "/" and text.startswith("/*", i):
            i = end = scan_block_comment(text, i)
            continue
        has_sig = True
        j = i + 1
        if c in "'\"":
            j = scan_string(text, i)[0]
            last = c
        elif c == "`":
            j = scan_template(text, i)
            last = c
        elif c == "/" and (last == "" or last in _REGEX_AFTER):
            k = scan_regex(text, i)
            if k is not None:
                j = k
            last = "r" if k is not None else c
        else:
            if c in "([{":
                depth += 1
            elif c in ")]}":
                depth = max(0, depth - 1)
            last = c
        i = end = j
    if has_sig:
        out.append((start, end))
    return [(a, _trim(text, a, b)) for a, b in out]


def _trim(text: str, start: int, end: int) -> int:
    while end > start + 1 and text[end - 1].isspace():
        end -= 1
    return end
