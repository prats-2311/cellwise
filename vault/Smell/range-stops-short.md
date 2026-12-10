---
type: Smell
name: range-stops-short
title: Range that stops short of the numbers next to it
order: 5
query: |
  MATCH (i:Cell)-[:FEEDS]->(c:Cell)
  WHERE i.sheet = c.sheet AND c.formula CONTAINS ':'
  WITH c, i.col AS col, min(i.row) AS top, max(i.row) AS bottom, count(i) AS n
  WHERE n >= 3
  MATCH (x:Cell {sheet: c.sheet, col: col})
  WHERE x.formula = '' AND x.num IS NOT NULL AND NOT (x)-[:FEEDS]->()
    AND (x.row = bottom + 1 OR x.row = top - 1)
  WITH DISTINCT c, col, top, bottom
  MATCH (x:Cell {sheet: c.sheet, col: col})
  WHERE x.formula = '' AND x.num IS NOT NULL AND NOT (x)-[:FEEDS]->()
    AND (x.row > bottom OR x.row < top)
  WITH c, col, top, bottom, collect({key: x.key, row: x.row}) AS outside
  MATCH (t:Cell {sheet: c.sheet, col: col, row: top})
  MATCH (b:Cell {sheet: c.sheet, col: col, row: bottom})
  RETURN c.key AS cell, {
    formula: c.formula,
    top: t.key,
    bottom: b.key,
    top_row: top,
    bottom_row: bottom,
    outside: outside
  } AS evidence
---
A formula reads a range of three or more cells down one column, and the cell just past either end of that range holds a number that no formula reads. The range most likely should have included it: a row added after the formula was written, or a selection dragged one row short. This is the shape of the Reinhart–Rogoff error (2013), where an average across countries left out the last rows of its column. The check reports the formula, its range, and every unread number running on from the range's edge, so a reviewer can widen the range or record that the exclusion is intentional.
