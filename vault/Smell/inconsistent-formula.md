---
type: Smell
name: inconsistent-formula
title: Formula that breaks its neighbours' pattern
order: 3
CITES:
  - "[[Research/barowy-2018-excelint]]"
query: |
  MATCH (c:Cell)
  WHERE c.formula <> ''
  MATCH (a:Cell {sheet: c.sheet, row: c.row, col: c.col - 1})
  MATCH (b:Cell {sheet: c.sheet, row: c.row, col: c.col + 1})
  WHERE a.formula <> '' AND b.formula <> '' AND a.sig = b.sig AND c.sig <> a.sig
  RETURN c.key AS cell, {
    direction: 'row',
    formula: c.formula,
    neighbours: [a.key, b.key],
    neighbour_formulas: [a.formula, b.formula]
  } AS evidence
  UNION ALL
  MATCH (c:Cell)
  WHERE c.formula <> ''
  MATCH (a:Cell {sheet: c.sheet, row: c.row - 1, col: c.col})
  MATCH (b:Cell {sheet: c.sheet, row: c.row + 1, col: c.col})
  WHERE a.formula <> '' AND b.formula <> '' AND a.sig = b.sig AND c.sig <> a.sig
  RETURN c.key AS cell, {
    direction: 'column',
    formula: c.formula,
    neighbours: [a.key, b.key],
    neighbour_formulas: [a.formula, b.formula]
  } AS evidence
---
A formula cell has immediate neighbours on both sides (left and right in the same row, or above and below in the same column) whose R1C1 formula signatures match each other, while this cell uses a different signature. In financial tables, copied rows and columns almost always share one structural pattern, so a single outlier often signals a manual override, a typo in a constant, or a stale formula after a copy-paste edit. Inspect the cell against its neighbours and align its formula or record a decision if the difference is intentional.
