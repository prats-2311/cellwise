---
type: Smell
name: input-ignored
title: Input the sheet ignores
order: 1
query: |
  MATCH (c:Cell)
  WHERE c.formula = '' AND c.num IS NOT NULL AND c.num <> 0 AND c.num <> 1
    AND NOT (c)-[:FEEDS]->()
  MATCH (f:Cell {sheet: c.sheet, row: c.row})
  WHERE f.formula <> ''
  UNWIND [i IN range(0, size(f.lits) - 1) | {i: i, n: f.lits[i]}] AS item
  WITH c, f, item.i AS lit_idx, item.n AS lit,
    CASE
      WHEN abs(item.n - c.num) <= 1e-9 THEN 'x'
      WHEN abs(item.n - (1 + c.num)) <= 1e-9 THEN '1+x'
      WHEN abs(item.n - (1 - c.num)) <= 1e-9 THEN '1-x'
      WHEN abs(item.n - c.num * 100.0) <= 1e-9 THEN 'x*100'
      WHEN abs(item.n - c.num / 100.0) <= 1e-9 THEN 'x/100'
      ELSE null
    END AS rel
  WHERE rel IS NOT NULL
  RETURN c.key AS cell, {
    value: c.num,
    typed_number: lit,
    relation: rel,
    used_instead_in: f.key,
    col: f.col,
    lit_idx: lit_idx
  } AS evidence
---
An input cell holds a number on the same row as a formula, yet no formula reads that cell. Instead, a formula on that row hardcodes the same number (or a direct transform such as 1+x, 1-x, x*100, or x/100). Editing the input cell therefore moves no totals at all, giving reviewers a false sense of control. Replace the typed-in constant in the formula with a reference to the input cell so sensitivity changes flow through the model.
