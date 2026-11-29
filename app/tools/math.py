"""Safe arithmetic for checking answers: numbers, variables, + - * / ** %, and a few functions."""

import ast
import math
import operator

_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "radians": math.radians,
    "degrees": math.degrees,
    "min": min,
    "max": max,
}
_CONSTS = {"pi": math.pi, "e": math.e}


class MathError(ValueError):
    pass


def safe_eval(expr: str, variables: dict[str, float] | None = None) -> float:
    """Evaluate `expr` with `variables`. Raises MathError for anything but plain arithmetic."""
    names = {**_CONSTS, **(variables or {})}
    try:
        tree = ast.parse(expr.replace("^", "**"), mode="eval")
    except SyntaxError as e:
        raise MathError(f"can't read {expr!r}") from e

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            return node.value
        if isinstance(node, ast.Name):
            if node.id not in names:
                raise MathError(f"unknown name {node.id!r}")
            return names[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise MathError("exponent too large")
            return _BIN[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](ev(node.operand))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCS
            and not node.keywords
        ):
            return _FUNCS[node.func.id](*[ev(a) for a in node.args])
        raise MathError(f"not allowed in {expr!r}")

    try:
        return float(ev(tree))
    except (ZeroDivisionError, OverflowError, TypeError, ValueError) as e:
        if isinstance(e, MathError):
            raise
        raise MathError(f"can't evaluate {expr!r}: {e}") from e


def compute(expression: str, variables: dict[str, float]) -> dict:
    """Work out an arithmetic expression exactly.

    Args:
      expression: e.g. "(v**2 - u**2) / (2*a)". Allowed: + - * / ** % and sqrt, abs, round,
        sin, cos, tan, log, log10, exp, radians, degrees, min, max, pi, e.
      variables: values for the names used, e.g. {"v": 20, "u": 0, "a": 4}.

    Returns:
      {"value": number} or {"error": reason}.
    """
    try:
        return {"value": safe_eval(expression, variables)}
    except MathError as e:
        return {"error": str(e)}
