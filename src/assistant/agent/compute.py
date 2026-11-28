"""Deterministic compute tools for the agent: exact arithmetic and date math.

LLMs are unreliable at arithmetic and date offsets, so we hand those to real code
rather than ask the model to think harder — more robust and faster. These are pure,
side-effect-free functions (no DB, no network), exposed as read-only agent tools.

`calculate` evaluates an expression the safe way: parse to an AST and walk it against
an explicit allowlist of node types and functions — never `eval`. (Technique learned
from the MIT-licensed calc-mcp-server; written fresh here.) An allowlist alone still
lets a tiny input blow up (`9 ** 9 ** 9`), so there are resource caps too. Nothing
raises out of these functions: a bad input comes back as an "Error: ..." string, which
is exactly what the model needs to correct itself.
"""

import ast
import math
import operator
from datetime import date, timedelta

# --- calculate ---------------------------------------------------------------

_MAX_EXPR_LEN = 500  # reject absurd inputs outright
_MAX_DEPTH = 32  # cap nesting so a deep tree can't exhaust the stack
_MAX_POW_DIGITS = 4300  # a**b is refused if the result would exceed this many digits

_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARYOPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {
    "abs": abs, "round": round, "min": min, "max": max,
    "sqrt": math.sqrt, "floor": math.floor, "ceil": math.ceil,
    "pow": pow, "factorial": math.factorial, "gcd": math.gcd,
    "log": math.log, "log10": math.log10, "log2": math.log2, "exp": math.exp,
}  # fmt: skip
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
# Friendly symbols -> ASCII (1:1 maps; "^" -> "**" is handled separately as it is 1:2).
_SYMBOLS = str.maketrans({"×": "*", "·": "*", "÷": "/", "−": "-"})


def _guard_pow(base: float, exp: float) -> None:
    """Refuse a power whose result would be astronomically large (DoS guard)."""
    if (
        isinstance(base, float)
        or isinstance(exp, float)
        or exp < 0
        or base in (0, 1, -1)
    ):
        return  # floats overflow to inf (caught); these bases/exponents stay small
    if exp * math.log10(abs(base)) > _MAX_POW_DIGITS:
        raise ValueError("result too large")


def _eval(node: ast.AST, depth: int = 0) -> float:
    if depth > _MAX_DEPTH:
        raise ValueError("expression too deeply nested")
    if isinstance(node, ast.Expression):
        return _eval(node.body, depth)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("only numbers are allowed")  # noqa: TRY004
        return node.value
    if isinstance(node, ast.BinOp):
        op = _BINOPS.get(type(node.op))
        if op is None:
            raise ValueError("operator not allowed")
        left, right = _eval(node.left, depth + 1), _eval(node.right, depth + 1)
        if isinstance(node.op, ast.Pow):
            _guard_pow(left, right)
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise ValueError("division by zero")
        return op(left, right)
    if isinstance(node, ast.UnaryOp):
        op = _UNARYOPS.get(type(node.op))
        if op is None:
            raise ValueError("operator not allowed")
        return op(_eval(node.operand, depth + 1))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS:
            raise ValueError("unknown function")
        if node.keywords:
            raise ValueError("keyword arguments not allowed")
        return _FUNCS[node.func.id](*[_eval(a, depth + 1) for a in node.args])
    if isinstance(node, ast.Name):
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise ValueError(f"unknown name '{node.id}'")
    raise ValueError("unsupported expression")


def _format(x: float) -> str:
    if isinstance(x, bool):
        return str(int(x))
    if isinstance(x, int):
        return str(x)  # Python ints are exact at any size
    if not math.isfinite(x):
        return "Error: result is not a finite number"
    return f"{x:.12g}"  # 12 significant digits, so 0.1 + 0.2 reads 0.3


def calculate(expression: str) -> str:
    """Evaluate an arithmetic expression exactly, or return 'Error: ...'."""
    expr = (expression or "").strip()
    if not expr:
        return "Error: empty expression"
    if len(expr) > _MAX_EXPR_LEN:
        return f"Error: expression too long (max {_MAX_EXPR_LEN} characters)"
    expr = expr.replace("^", "**").translate(_SYMBOLS)
    try:
        result = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        return "Error: division by zero"
    except (ValueError, SyntaxError, TypeError, OverflowError) as exc:
        return f"Error: {exc}"
    return _format(result)


# --- date math ---------------------------------------------------------------


def _parse_date(s: str) -> date:
    return date.fromisoformat((s or "").strip())  # raises ValueError if malformed


def shift_date(start: str, days: int) -> str:
    """The date `days` after `start` (negative = before), with its weekday."""
    try:
        base = _parse_date(start)
    except (ValueError, AttributeError):
        return f"Error: '{start}' is not a date in YYYY-MM-DD form"
    try:
        n = int(days)
    except (ValueError, TypeError):
        return f"Error: days must be a whole number, got {days!r}"
    out = base + timedelta(days=n)
    return f"{out.isoformat()} ({out.strftime('%A')})"


def days_between(start: str, end: str) -> str:
    """Whole days from `start` to `end` (negative if end is earlier), with weekdays."""
    try:
        a, b = _parse_date(start), _parse_date(end)
    except (ValueError, AttributeError):
        return "Error: both dates must be in YYYY-MM-DD form"
    delta = (b - a).days
    return (
        f"{delta} days ({a.isoformat()} {a.strftime('%A')} -> "
        f"{b.isoformat()} {b.strftime('%A')})"
    )
