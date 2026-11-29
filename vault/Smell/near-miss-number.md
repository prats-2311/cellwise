---
type: Smell
name: near-miss-number
title: Number slightly off from its neighbours'
order: 4
CITES:
  - "[[Research/barowy-2018-excelint]]"
  - "[[Research/hermans-2012-formula-smells]]"
query: |
  MATCH (c:Cell) WHERE c.formula <> '' AND (c)<-[:FEEDS]-()
  MATCH (a:Cell {sheet: c.sheet, row: c.row, col: c.col - 1}), (b:Cell {sheet: c.sheet, row: c.row, col: c.col + 1})
  WHERE a.formula <> '' AND b.formula <> '' AND a.sig = b.sig AND c.sig <> a.sig AND c.msig = a.msig
    AND size(c.lits) = size(a.lits) AND size(c.lits) > 0
  OPTIONAL MATCH (a2:Cell {sheet: c.sheet, row: c.row, col: c.col - 2})
  OPTIONAL MATCH (b2:Cell {sheet: c.sheet, row: c.row, col: c.col + 2})
  WITH c, a, b, a2, b2, [i IN range(0, size(c.lits) - 1) WHERE c.lits[i] <> a.lits[i]] AS diff
  WHERE size(diff) = 1 AND (a2.sig = a.sig OR b2.sig = a.sig)
  WITH c, a, b, c.lits[diff[0]] AS used, a.lits[diff[0]] AS expected
  WHERE expected <> 0 AND abs(used - expected) <= 0.2 * abs(expected)
    AND NOT (used IN [28.0, 29.0, 30.0, 31.0, 365.0, 366.0] AND expected IN [28.0, 29.0, 30.0, 31.0, 365.0, 366.0])
  RETURN c.key AS cell, {direction: 'row', formula: c.formula, used: used, expected: expected,
    neighbours: [a.key, b.key], neighbour_formulas: [a.formula, b.formula]} AS evidence
  UNION ALL
  MATCH (c:Cell) WHERE c.formula <> '' AND (c)<-[:FEEDS]-()
  MATCH (a:Cell {sheet: c.sheet, row: c.row - 1, col: c.col}), (b:Cell {sheet: c.sheet, row: c.row + 1, col: c.col})
  WHERE a.formula <> '' AND b.formula <> '' AND a.sig = b.sig AND c.sig <> a.sig AND c.msig = a.msig
    AND size(c.lits) = size(a.lits) AND size(c.lits) > 0
  OPTIONAL MATCH (a2:Cell {sheet: c.sheet, row: c.row - 2, col: c.col})
  OPTIONAL MATCH (b2:Cell {sheet: c.sheet, row: c.row + 2, col: c.col})
  WITH c, a, b, a2, b2, [i IN range(0, size(c.lits) - 1) WHERE c.lits[i] <> a.lits[i]] AS diff
  WHERE size(diff) = 1 AND (a2.sig = a.sig OR b2.sig = a.sig)
  WITH c, a, b, c.lits[diff[0]] AS used, a.lits[diff[0]] AS expected
  WHERE expected <> 0 AND abs(used - expected) <= 0.2 * abs(expected)
    AND NOT (used IN [28.0, 29.0, 30.0, 31.0, 365.0, 366.0] AND expected IN [28.0, 29.0, 30.0, 31.0, 365.0, 366.0])
  RETURN c.key AS cell, {direction: 'column', formula: c.formula, used: used, expected: expected,
    neighbours: [a.key, b.key], neighbour_formulas: [a.formula, b.formula]} AS evidence
---
A formula has the same shape as the formulas on both sides of it (left and right, or above and below), and the pattern continues at least one more cell, but one typed-in number differs slightly: within 20% of the number its neighbours use. Copied rows and columns normally repeat their constants exactly, so a near miss like 0.5895 among 0.5995 is a classic transposition or retyping slip. Day counts (28 to 31, 365 and 366) are skipped because months and years legitimately differ, and a formula must read at least one cell, so plain typed-in values are not compared. Check the number against its neighbours; fix it, or record a decision if the difference is intentional.
