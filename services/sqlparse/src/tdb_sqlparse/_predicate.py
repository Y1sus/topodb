# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Evalúa si un WHERE es siempre verdadero (plegado de constantes) para no confiar en tautologías.
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from sqlglot import exp

T, F, U, C = "T", "F", "?", "C"
_UNKNOWN: Any = object()

_SELECTS = (exp.Query, exp.Exists, exp.Any, exp.All)
_CMP = (exp.EQ, exp.NEQ, exp.LT, exp.LTE, exp.GT, exp.GTE, exp.NullSafeEQ)
_SAME_TRUE = (exp.EQ, exp.NullSafeEQ, exp.LTE, exp.GTE)
_SAME_FALSE = (exp.NEQ, exp.LT, exp.GT)


def always_true(where: exp.Expr, mysql: bool) -> bool:
    """True si el predicado es verdadero para todas las filas (o no depende de ellas)."""
    return _truth(where, mysql) in (T, U)


def _row_independent(e: exp.Expr) -> bool:
    for node in e.walk():
        if isinstance(node, exp.Func) and not isinstance(node, exp.Cast):
            return False
        if isinstance(node, (exp.Column, exp.Star, *_SELECTS)):
            return False
    return True


def _col_key(c: exp.Column) -> tuple[Any, ...]:
    return tuple(
        (p.name if p.args.get("quoted") else p.name.lower()) for p in c.parts if p is not None
    )


def _value(e: exp.Expr, mysql: bool) -> Any:
    """Valor constante (Decimal, str, bool, None=NULL) o _UNKNOWN."""
    if isinstance(e, exp.Paren):
        return _value(e.this, mysql)
    if isinstance(e, exp.Boolean):
        return bool(e.this)
    if isinstance(e, exp.Null):
        return None
    if isinstance(e, exp.Literal):
        if e.is_string:
            return e.name
        try:
            return Decimal(e.name)
        except InvalidOperation:
            return _UNKNOWN
    if isinstance(e, exp.Cast):
        v = _value(e.this, mysql)
        return v if isinstance(v, (Decimal, bool)) else _UNKNOWN
    if isinstance(e, exp.Neg):
        v = _value(e.this, mysql)
        return -v if isinstance(v, Decimal) else _UNKNOWN
    if isinstance(e, (exp.Add, exp.Sub, exp.Mul)):
        a, b = _value(e.this, mysql), _value(e.expression, mysql)
        if isinstance(a, Decimal) and isinstance(b, Decimal):
            return a + b if isinstance(e, exp.Add) else a - b if isinstance(e, exp.Sub) else a * b
        return _UNKNOWN
    return _UNKNOWN


def _norm(v: Any, mysql: bool) -> Any:
    if isinstance(v, bool):
        return Decimal(int(v)) if mysql else v
    if isinstance(v, str) and mysql:
        return v.casefold().rstrip(" ")
    return v


def _compare(op: exp.Expr, a: Any, b: Any, mysql: bool) -> str:
    if a is _UNKNOWN or b is _UNKNOWN:
        return U
    if a is None or b is None:
        return T if isinstance(op, exp.NullSafeEQ) and a is None and b is None else F
    a, b = _norm(a, mysql), _norm(b, mysql)
    if type(a) is not type(b):
        return U
    res = {
        exp.EQ: a == b,
        exp.NullSafeEQ: a == b,
        exp.NEQ: a != b,
        exp.LT: a < b,
        exp.LTE: a <= b,
        exp.GT: a > b,
        exp.GTE: a >= b,
    }[type(op)]
    return T if res else F


def _like(a: Any, b: Any) -> str:
    if not (isinstance(a, str) and isinstance(b, str)) or "\\" in b:
        return U
    import re

    rx = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in b)
    return T if re.fullmatch(rx, a, re.DOTALL | re.IGNORECASE) else F


def _truth(e: exp.Expr, mysql: bool) -> str:
    res = _truth_raw(e, mysql)
    if e.args.get("negate") is True:
        return {T: F, F: T}.get(res, res)
    return res


def _truth_raw(e: exp.Expr, mysql: bool) -> str:
    """T siempre verdadero, F siempre falso/NULL, U constante desconocida, C depende de filas."""
    if isinstance(e, exp.Paren):
        return _truth(e.this, mysql)
    if isinstance(e, exp.Not):
        inner = _truth(e.this, mysql)
        return {T: F, F: T}.get(inner, inner)
    if isinstance(e, exp.And):
        parts = [_truth(x, mysql) for x in (e.this, e.expression)]
        if F in parts:
            return F
        if C in parts:
            return C
        return T if all(p == T for p in parts) else U
    if isinstance(e, exp.Or):
        parts = [_truth(x, mysql) for x in (e.this, e.expression)]
        if T in parts:
            return T
        if U in parts:
            return U
        return F if all(p == F for p in parts) else C
    if isinstance(e, exp.Xor):
        parts = [_truth(x, mysql) for x in (e.this, e.expression)]
        if all(p in (T, F) for p in parts):
            return T if (parts[0] == T) != (parts[1] == T) else F
        return C if C in parts else U
    if isinstance(e, exp.Cast) and _value(e, mysql) is not _UNKNOWN:
        return _truth(e.this, mysql)
    if isinstance(e, _CMP):
        return _comparison(e, mysql)
    if isinstance(e, exp.In):
        return _in(e, mysql)
    if isinstance(e, exp.Between):
        vals = [_value(x, mysql) for x in (e.this, e.args.get("low"), e.args.get("high"))]
        if all(isinstance(v, Decimal) for v in vals):
            return T if vals[1] <= vals[0] <= vals[2] else F
        return U if _row_independent(e) else C
    if isinstance(e, exp.Is):
        return _is(e, mysql)
    if isinstance(e, exp.Like) and not e.args.get("escape"):
        a, b = _value(e.this, mysql), _value(e.expression, mysql)
        if _UNKNOWN not in (a, b):
            return _like(a, b)
    v = _value(e, mysql)
    if v is not _UNKNOWN:
        if v is None:
            return F
        if isinstance(v, bool):
            return T if v else F
        if isinstance(v, Decimal):
            return T if v != 0 else F
        return U
    return U if _row_independent(e) else C


def _comparison(e: exp.Expr, mysql: bool) -> str:
    left, right = e.this, e.expression
    if isinstance(left, exp.Column) and isinstance(right, exp.Column):
        if _col_key(left) == _col_key(right):
            return T if isinstance(e, _SAME_TRUE) else F
        return C
    a, b = _value(left, mysql), _value(right, mysql)
    if _UNKNOWN not in (a, b):
        return _compare(e, a, b, mysql)
    return U if _row_independent(e) else C


def _in(e: exp.Expr, mysql: bool) -> str:
    items = e.args.get("expressions") or []
    if e.args.get("query") or e.args.get("unnest") or e.args.get("field") or not items:
        return C
    this = e.this
    if isinstance(this, exp.Column):
        same = any(isinstance(x, exp.Column) and _col_key(x) == _col_key(this) for x in items)
        return T if same else C
    a = _value(this, mysql)
    if a is _UNKNOWN:
        return U if _row_independent(e) else C
    vals = [_value(x, mysql) for x in items]
    if _UNKNOWN in vals:
        return U if _row_independent(e) else C
    if a is None:
        return F
    if any(v is not None and _compare(exp.EQ(), a, v, mysql) == T for v in vals):
        return T
    return U if None in vals else F


def _is(e: exp.Expr, mysql: bool) -> str:
    left, right = e.this, e.expression
    if isinstance(left, exp.Column) and not isinstance(right, (exp.Null, exp.Boolean)):
        return C
    if not _row_independent(e):
        return C
    a = _value(left, mysql)
    if a is _UNKNOWN:
        return U
    if isinstance(right, exp.Null):
        return T if a is None else F
    if isinstance(right, exp.Boolean):
        if a is None:
            return F
        truth = (a != 0) if isinstance(a, Decimal) else a if isinstance(a, bool) else _UNKNOWN
        return U if truth is _UNKNOWN else T if truth == bool(right.this) else F
    return U
