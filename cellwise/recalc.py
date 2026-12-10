"""Recompute Excel formulas for the functions real workbooks mostly use.

Anything outside that set raises Unsupported, so a preview says "not recomputed"
instead of guessing a number.
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

from cellwise.refs import col_to_num, num_to_col

Getter = Callable[[str, str], object]


class Unsupported(Exception):
    """A function or construct this evaluator doesn't implement."""


class EvalError(Exception):
    """An Excel error value such as #DIV/0! or #VALUE!."""


_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<ref>(?:(?:'[^']+'|[A-Za-z0-9_.]+)!)?\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)(?![A-Za-z0-9_(])
  | (?P<func>[A-Z][A-Z0-9.]*)\(
  | (?P<bool>TRUE|FALSE)\b
  | (?P<op><>|<=|>=|[-+*/^&=<>%(),])
""", re.VERBOSE)


def _tokens(formula: str) -> list[tuple[str, str]]:
    out, pos = [], 0
    while pos < len(formula):
        m = _TOKEN.match(formula, pos)
        if not m:
            raise Unsupported(f"can't parse {formula[pos:pos + 12]!r}")
        pos = m.end()
        if m.lastgroup != "ws":
            out.append((m.lastgroup, m.group(m.lastgroup)))
    return out


def _num(v) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        raise EvalError("#VALUE!") from None


def _text(v) -> str:
    # as Excel joins text: 10.0 & "x" is "10x", a blank is ""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _flat(args) -> list:
    out = []
    for a in args:
        out.extend(a if isinstance(a, list) else [a])
    return out


def _numbers(args) -> list[float]:
    # In ranges, Excel aggregate functions skip blanks and text
    return [float(v) for v in _flat(args) if isinstance(v, (int, float)) and not isinstance(v, bool)]


def _round(x, n=0):
    q = Decimal(1).scaleb(-int(_num(n)))
    return float(Decimal(str(_num(x))).quantize(q, rounding=ROUND_HALF_UP))


def _criterion(crit):
    m = re.match(r"^(<=|>=|<>|<|>|=)?(.*)$", str(crit)) if isinstance(crit, str) else None
    op, raw = (m.group(1) or "=", m.group(2)) if m else ("=", crit)
    try:
        target = float(raw)
    except (TypeError, ValueError):
        target = raw
    ops = {"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b,
           ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, ">=": lambda a, b: a >= b}

    def test(v):
        try:
            return ops[op](float(v) if isinstance(target, float) else v, target)
        except (TypeError, ValueError):
            return False
    return test


def _sumif(rng, crit, sum_rng=None):
    test, sum_rng = _criterion(crit), sum_rng if sum_rng is not None else rng
    return sum(_num(s) for v, s in zip(rng, sum_rng) if test(v))


def _average(*a):
    nums = _numbers(a)
    if not nums:
        raise EvalError("#DIV/0!")
    return sum(nums) / len(nums)


FUNCS = {
    "SUM": lambda *a: sum(_numbers(a)),
    "MIN": lambda *a: min(_numbers(a), default=0.0),
    "MAX": lambda *a: max(_numbers(a), default=0.0),
    "AVERAGE": _average,
    "COUNT": lambda *a: float(len(_numbers(a))),
    "ABS": lambda x: abs(_num(x)),
    "ROUND": _round,
    "SUMIF": _sumif,
}


class _Parser:
    # Excel precedence, low → high: comparison, &, + -, * /, ^, %, unary -
    def __init__(self, tokens, sheet, sheets, get):
        self.t, self.i, self.sheet, self.sheets, self.get = tokens, 0, sheet, sheets, get

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, value=None):
        tok = self.peek()
        if value is not None and tok[1] != value:
            raise Unsupported(f"expected {value!r}")
        self.i += 1
        return tok

    def parse(self):
        v = self.comparison()
        if self.i != len(self.t):
            raise Unsupported(f"unexpected {self.peek()[1]!r}")
        return v

    def comparison(self):
        left = self.concat()
        while self.peek()[1] in ("=", "<>", "<", ">", "<=", ">="):
            op = self.take()[1]
            right = self.concat()
            a, b = (left, right) if isinstance(left, str) or isinstance(right, str) else (_num(left), _num(right))
            left = {"=": a == b, "<>": a != b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
        return left

    def concat(self):
        left = self.additive()
        while self.peek()[1] == "&":
            self.take()
            right = self.additive()
            left = f"{_text(left)}{_text(right)}"
        return left

    def additive(self):
        left = self.term()
        while self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            right = self.term()
            left = _num(left) + _num(right) if op == "+" else _num(left) - _num(right)
        return left

    def term(self):
        left = self.power()
        while self.peek()[1] in ("*", "/"):
            op = self.take()[1]
            right = self.power()
            if op == "*":
                left = _num(left) * _num(right)
            else:
                if _num(right) == 0:
                    raise EvalError("#DIV/0!")
                left = _num(left) / _num(right)
        return left

    def power(self):
        left = self.percent()
        while self.peek()[1] == "^":
            self.take()
            left = _num(left) ** _num(self.percent())
        return left

    def percent(self):
        v = self.unary()
        while self.peek()[1] == "%":
            self.take()
            v = _num(v) / 100
        return v

    def unary(self):
        if self.peek()[1] in ("-", "+"):
            op = self.take()[1]
            v = _num(self.unary())
            return -v if op == "-" else v
        return self.atom()

    def atom(self):
        kind, val = self.take()
        if kind == "num":
            return float(val)
        if kind == "str":
            return val[1:-1].replace('""', '"')
        if kind == "bool":
            return val == "TRUE"
        if kind == "ref":
            return self.ref(val)
        if kind == "func":
            name = val
            args = []
            if self.peek()[1] != ")":
                args.append(self.comparison())
                while self.peek()[1] == ",":
                    self.take()
                    args.append(self.comparison())
            self.take(")")
            if name == "IF":
                cond, yes = args[0], args[1] if len(args) > 1 else True
                no = args[2] if len(args) > 2 else False
                return yes if (_num(cond) if not isinstance(cond, str) else bool(cond)) else no
            if name not in FUNCS:
                raise Unsupported(f"function {name}")
            return FUNCS[name](*args)
        if val == "(":
            v = self.comparison()
            self.take(")")
            return v
        raise Unsupported(f"unexpected {val!r}")

    def ref(self, text):
        sheet = self.sheet
        if "!" in text:
            sheet, text = text.rsplit("!", 1)
            sheet = sheet.strip("'")
            if sheet not in self.sheets:
                raise Unsupported(f"external reference {sheet}!{text}")
        text = text.replace("$", "")
        if ":" not in text:
            return self.get(sheet, text)
        a, b = text.split(":")
        ca, ra = col_to_num(re.match(r"[A-Z]+", a).group()), int(re.search(r"\d+", a).group())
        cb, rb = col_to_num(re.match(r"[A-Z]+", b).group()), int(re.search(r"\d+", b).group())
        return [self.get(sheet, f"{num_to_col(c)}{r}")
                for c in range(min(ca, cb), max(ca, cb) + 1) for r in range(min(ra, rb), max(ra, rb) + 1)]


def evaluate(formula: str, sheet: str, get: Getter, sheets: set[str]):
    return _Parser(_tokens(formula), sheet, sheets, get).parse()
