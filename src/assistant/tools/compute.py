"""Compute tools for the agent: exact arithmetic, date math and the time now.

LLMs are unreliable at arithmetic and date offsets, so we hand those to real code
rather than ask the model to think harder — more robust and faster. These are
side-effect-free functions (no DB, no network), exposed as read-only agent tools;
all but `current_time`, which reads the clock, are pure.

`calculate` evaluates an expression the safe way: parse to an AST and walk it against
an explicit allowlist of node types and functions — never `eval`. (Technique learned
from the MIT-licensed calc-mcp-server; written fresh here.) An allowlist alone still
lets a tiny input blow up (`9 ** 9 ** 9`), so there are resource caps too. A bad
input fails (`Failure`) with an "Error: ..." message, which is exactly what the model
needs to correct itself.
"""

import ast
import math
import operator
from datetime import date, timedelta

from assistant import clock
from assistant.tools import when
from assistant.tools.tool import Failure, Tool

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
        raise Failure("Error: result is not a finite number")
    return f"{x:.12g}"  # 12 significant digits, so 0.1 + 0.2 reads 0.3


def _calculate(expression: str) -> str:
    """Evaluate an arithmetic expression exactly, or fail with 'Error: ...'."""
    expr = (expression or "").strip()
    if not expr:
        raise Failure("Error: empty expression")
    if len(expr) > _MAX_EXPR_LEN:
        raise Failure(f"Error: expression too long (max {_MAX_EXPR_LEN} characters)")
    expr = expr.replace("^", "**").translate(_SYMBOLS)
    try:
        result = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        raise Failure("Error: division by zero") from None
    except (ValueError, SyntaxError, TypeError, OverflowError) as exc:
        raise Failure(f"Error: {exc}") from None
    return _format(result)


# --- date math ---------------------------------------------------------------


def _parse_date(s: str) -> date:
    return date.fromisoformat((s or "").strip())  # raises ValueError if malformed


def _shift_date(start: str, days: int) -> str:
    """The date `days` after `start` (negative = before), with its weekday."""
    try:
        base = _parse_date(start)
    except (ValueError, AttributeError):
        raise Failure(f"Error: '{start}' is not a date in YYYY-MM-DD form") from None
    try:
        n = int(days)
    except (ValueError, TypeError):
        raise Failure(f"Error: days must be a whole number, got {days!r}") from None
    out = base + timedelta(days=n)
    return f"{out.isoformat()} ({out.strftime('%A')})"


def _days_between(start: str, end: str) -> str:
    """Whole days from `start` to `end` (negative if end is earlier), with weekdays."""
    try:
        a, b = _parse_date(start), _parse_date(end)
    except (ValueError, AttributeError):
        raise Failure("Error: both dates must be in YYYY-MM-DD form") from None
    delta = (b - a).days
    return (
        f"{delta} days ({a.isoformat()} {a.strftime('%A')} -> "
        f"{b.isoformat()} {b.strftime('%A')})"
    )


def _current_time() -> str:
    """The date and time now: '2026-12-04 (Friday) at 11:39'."""
    now = clock.local_now()
    return when.label(now.date(), f"{now:%H:%M}")


calculate = Tool(
    name="calculate",
    description="Evaluate an arithmetic expression exactly (+ - * / % **, "
    "parentheses, sqrt/round/abs/min/max/floor/ceil). Use for ANY calculation "
    "instead of doing the math yourself.",
    parameters={
        "type": "object",
        "properties": {
            "expression": {
                "type": "string",
                "description": "The expression to evaluate, e.g. '40 / 0.8' or "
                "'(12*60) - (11*60+15)'.",
            }
        },
        "required": ["expression"],
    },
    run=_calculate,
    asks=False,
)

shift_date = Tool(
    name="shift_date",
    description="Get the date a number of days before or after a date "
    "(negative days = before), with its weekday. Use for 'the day before/after "
    "<date>' or 'N days from <date>' instead of counting by hand.",
    parameters={
        "type": "object",
        "properties": {
            "start": {
                "type": "string",
                "description": "The starting date in 'YYYY-MM-DD'.",
            },
            "days": {
                "type": "integer",
                "description": "Days to add; negative for earlier (-1 = the day before).",
            },
        },
        "required": ["start", "days"],
    },
    run=_shift_date,
    asks=False,
)

days_between = Tool(
    name="days_between",
    description="Count the whole days from one date to another (negative if "
    "the end is earlier), with each weekday. Use for 'how many days until/between'.",
    parameters={
        "type": "object",
        "properties": {
            "start": {
                "type": "string",
                "description": "The earlier date in 'YYYY-MM-DD'.",
            },
            "end": {"type": "string", "description": "The later date in 'YYYY-MM-DD'."},
        },
        "required": ["start", "end"],
    },
    run=_days_between,
    asks=False,
)

current_time = Tool(
    name="current_time",
    description="The date and time now on this computer. Use it when the answer "
    "depends on the time now: what time it is, later today, tonight.",
    parameters={"type": "object", "properties": {}, "required": []},
    run=_current_time,
    asks=False,
)
