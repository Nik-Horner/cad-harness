"""Safe arithmetic for parameters: "pi_w + 2*wall", "max(6, wall*4)".

An AST walk, not eval(). Names resolve through the parameter table (which
may itself hold expressions; cycles are an error, not a hang).
"""

from __future__ import annotations

import ast
import math
from typing import Any

_FUNCS = {
    "min": min,
    "max": max,
    "abs": abs,
    "round": round,
    "sqrt": math.sqrt,
    "floor": math.floor,
    "ceil": math.ceil,
}


class ExprError(ValueError):
    pass


def evaluate(value: Any, params: dict[str, Any] | None = None, _stack: tuple[str, ...] = ()) -> float:
    """Number → float. String → parsed expression. Anything else → error."""
    if isinstance(value, bool):
        raise ExprError("booleans are not numbers")
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            raise ExprError("not a finite number")
        return float(value)
    if not isinstance(value, str):
        raise ExprError(f"cannot evaluate {type(value).__name__}")
    src = value.strip()
    if not src:
        raise ExprError("empty expression")
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as e:
        raise ExprError(f"bad expression '{src}'") from e
    return _eval(tree.body, params or {}, _stack)


def _eval(node: ast.AST, params: dict[str, Any], stack: tuple[str, ...]) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in stack:
            raise ExprError(f"parameter '{node.id}' refers to itself")
        if node.id not in params:
            raise ExprError(f"unknown parameter '{node.id}'")
        return evaluate(params[node.id], params, stack + (node.id,))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval(node.operand, params, stack)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod)):
        a = _eval(node.left, params, stack)
        b = _eval(node.right, params, stack)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            if b == 0:
                raise ExprError("division by zero")
            return a / b
        if isinstance(node.op, ast.Mod):
            if b == 0:
                raise ExprError("division by zero")
            return a % b
        if abs(b) > 16:
            raise ExprError("exponent too large")
        return a**b
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        if node.keywords:
            raise ExprError("keyword arguments are not allowed")
        args = [_eval(a, params, stack) for a in node.args]
        try:
            return float(_FUNCS[node.func.id](*args))
        except (TypeError, ValueError) as e:
            raise ExprError(f"{node.func.id}: {e}") from e
    raise ExprError("only numbers, parameters, + - * / and min/max/abs/round/sqrt are allowed")


def references(value: Any) -> set[str]:
    """Parameter names an expression mentions (for dirty tracking)."""
    if not isinstance(value, str):
        return set()
    try:
        tree = ast.parse(value.strip(), mode="eval")
    except SyntaxError:
        return set()
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in _FUNCS}
