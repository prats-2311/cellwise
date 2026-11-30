"""Checks an agent's own Cypher for the traps that make it silently wrong, or hang the graph.

Reachability over FEEDS has three tempting spellings and only one safe one:
  -[:FEEDS*0..5]->          stops at 5 steps and silently drops anything further away;
  -[:FEEDS*]-> / ->+        with no selector, enumerates every path and can hang a real workbook;
  SHORTEST 1 (a)-[:FEEDS]->+(b)   complete and fast: what Cellwise itself uses.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

RECIPE = (
    "Everything that feeds a cell:  MATCH p = SHORTEST 1 (c:Cell)-[:FEEDS]->+(t:Cell {key: $key}) "
    "RETURN DISTINCT c.key, length(p) AS steps\n"
    "Everything a cell feeds:      MATCH p = SHORTEST 1 (s:Cell {key: $key})-[:FEEDS]->+(t:Cell) "
    "RETURN DISTINCT t.key, length(p) AS steps"
)

_STRING = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|FOREACH|LOAD\s+CSV)\b", re.IGNORECASE)
_SELECTOR = re.compile(r"\b(SHORTEST|ANY)\b", re.IGNORECASE)
# variable-length relationships: [:FEEDS*], [r:FEEDS*1..], [:FEEDS*..5], [:FEEDS*0..5], [:FEEDS*5]
_VARLEN = re.compile(r"\[\s*\w*\s*:\s*FEEDS\s*\*\s*(\d*)\s*(\.\.)?\s*(\d*)\s*\]", re.IGNORECASE)
# quantified path patterns: -[:FEEDS]->+   ->*   ->{1,5}   ->{,5}   ->{1,}   ->{5}
_QUANT = re.compile(r"\[\s*\w*\s*:\s*FEEDS\s*\]\s*->\s*(\+|\*|\{\s*(\d*)\s*(,)?\s*(\d*)\s*\})", re.IGNORECASE)


@dataclass
class Verdict:
    refusal: str | None = None              # why the query must not run
    bound: int | None = None                # the smallest step limit on a FEEDS path, if any
    strings: list[str] = field(default_factory=list)  # string literals: candidate cell keys


def check(query: str) -> Verdict:
    strings = [s[1:-1] for s in _STRING.findall(query)]
    code = _STRING.sub("''", query)  # keywords inside strings are data, not Cypher
    if _WRITE.search(code):
        return Verdict(refusal="read_cypher is read-only; writes go through apply_edit and decide", strings=strings)
    selector = bool(_SELECTOR.search(code))
    limits: list[int] = []
    unbounded = False
    for m in _VARLEN.finditer(code):
        low, dots, high = m.groups()
        upper = high if dots else low
        if upper:
            limits.append(int(upper))
        else:
            unbounded = True
    for m in _QUANT.finditer(code):
        token, low, comma, high = m.groups()
        if token in ("+", "*"):
            unbounded = True
        elif comma:
            if high:
                limits.append(int(high))
            else:
                unbounded = True
        elif low:
            limits.append(int(low))
    if unbounded and not selector:
        return Verdict(refusal="a FEEDS path with no step limit and no SHORTEST selector enumerates every path "
                               "and can hang on a real workbook", strings=strings)
    return Verdict(bound=min(limits) if limits else None, strings=strings)
