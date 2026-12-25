"""Deterministic calculator: spoken math -> expression -> safe AST eval. The LLM never does arithmetic."""
import ast
import math
import operator
import re

_BIN = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
}
_UN = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "abs": abs, "round": round}

NUM = r"-?\d+(?:\.\d+)?"


class CalcError(ValueError):
    pass


def safe_eval(expr: str) -> float:
    try:
        tree = ast.parse(expr.replace("^", "**"), mode="eval")
    except SyntaxError as e:
        raise CalcError(f"not an expression: {expr!r}") from e

    def ev(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            left, right = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(right) > 1000 or abs(left) > 1e6):
                raise CalcError("exponent too large")
            try:
                return _BIN[type(n.op)](left, right)
            except ZeroDivisionError as e:
                raise CalcError("division by zero") from e
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UN:
            return _UN[type(n.op)](ev(n.operand))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS and not n.keywords:
            return _FUNCS[n.func.id](*[ev(a) for a in n.args])
        raise CalcError(f"unsupported: {ast.dump(n)[:60]}")

    return ev(tree)


_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_SCALES = {"hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
# Speech-to-text homophones, only trusted right after an operator word ("times for" -> "times 4").
_HOMOPHONES = {"for": "4", "fore": "4", "to": "2", "too": "2", "ate": "8", "won": "1"}
_OP_WORDS = r"(?:times|plus|minus|by|over|x|of)"


def words_to_numbers(text: str) -> str:
    """'twenty five times four' -> '25 times 4'. Leaves other words untouched."""
    text = re.sub(rf"\b({_OP_WORDS})\s+({'|'.join(_HOMOPHONES)})\b(?=\s*(?:[^\w\s]|$|{_OP_WORDS}\b))",
                  lambda m: f"{m.group(1)} {_HOMOPHONES[m.group(2)]}", text)
    out: list[str] = []
    total = current = 0
    in_num = False

    def flush():
        nonlocal total, current, in_num
        if in_num:
            out.append(str(total + current))
        total = current = 0
        in_num = False

    for tok in re.findall(r"[a-z]+(?:-[a-z]+)?|[^a-z]+", text):
        parts = tok.split("-")
        if all(p in _UNITS or p in _TENS or p in _SCALES for p in parts) and tok.strip():
            for p in parts:
                if p in _UNITS:
                    current += _UNITS[p]
                elif p in _TENS:
                    current += _TENS[p]
                elif p == "hundred":
                    current = (current or 1) * 100
                else:
                    total += (current or 1) * _SCALES[p]
                    current = 0
            in_num = True
        elif in_num and tok.strip() == "and":
            continue  # "one hundred and five"
        elif in_num and not tok.strip():
            continue
        else:
            flush()
            out.append(tok)
    flush()
    return re.sub(r"(\d)(?=[a-z])", r"\1 ", " ".join(x.strip() for x in out if x.strip()))


_REWRITES: list[tuple[str, str]] = [
    (r"(\d),(\d{3})", r"\1\2"),  # 1,200 -> 1200
    (rf"\badd ({NUM}) (?:and|to|plus) ({NUM})", r"\1 + \2"),
    (rf"\bsubtract ({NUM}) from ({NUM})", r"\2 - \1"),
    (rf"\bmultiply ({NUM}) (?:by|and|with) ({NUM})", r"\1 * \2"),
    (rf"\bdivide ({NUM}) (?:by|into) ({NUM})", r"\1 / \2"),
    (rf"\bsquare root of ({NUM})", r"sqrt(\1)"),
    (rf"({NUM})\s*(?:%|percent)\s+of\s+", r"(\1/100)*"),
    (rf"({NUM})\s*(?:%|percent)", r"(\1/100)"),
    (r"\bmultiplied by\b|\btimes\b|\binto\b", "*"),
    (r"\bdivided by\b|\bover\b", "/"),
    (r"\bplus\b", "+"),
    (r"\bminus\b", "-"),
    (r"\bto the power of\b|\braised to\b|\bpower\b", "**"),
    (r"\bsquared\b", "**2"),
    (r"\bcubed\b", "**3"),
    (r"\bmod(?:ulo)?\b", "%"),
    (r"(\d)\s*[x×]\s*(\d)", r"\1*\2"),
    (r"÷", "/"),
]

_MATH_RUN = re.compile(r"[\d.+\-*/%()\s]*(?:sqrt\()?[\d.+\-*/%()\s]+")


def parse_expression(text: str) -> str | None:
    """Turn natural language into an arithmetic expression, or None if no math found."""
    s = words_to_numbers(text.lower())
    for pat, rep in _REWRITES:
        s = re.sub(pat, rep, s)
    # keep only math characters and sqrt; take the longest run containing a digit
    s = re.sub(r"sqrt", "\x00", s)
    s = re.sub(r"[^\d.+\-*/%()\x00 ]", " ", s).replace("\x00", "sqrt")
    runs = [r.strip() for r in re.findall(r"(?:sqrt|[\d.+\-*/%() ])+", s)]
    runs = [r.strip(" +*/%") for r in runs if re.search(r"\d", r)]
    if not runs:
        return None
    expr = max(runs, key=len)
    expr = re.sub(r"\s+", " ", expr).strip()
    # balance a dangling "(" from partial matches
    expr += ")" * max(0, expr.count("(") - expr.count(")"))
    if not re.search(r"[+\-*/%]|sqrt", expr.lstrip("-")):
        return None  # a lone number is not a calculation (often a mis-heard operand)
    return expr or None


def format_number(x: float) -> str:
    if isinstance(x, float) and x.is_integer() and abs(x) < 1e15:
        return str(int(x))
    if isinstance(x, int):
        return str(x)
    return f"{x:.10g}"
