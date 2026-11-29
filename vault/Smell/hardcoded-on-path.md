---
type: Smell
name: hardcoded-on-path
title: Typed-in number on the way to a total
order: 2
query: |
  MATCH (f:Cell)
  WHERE f.formula <> '' AND ANY(n IN f.lits WHERE n <> 0 AND n <> 1)
  RETURN f.key AS cell, {
    typed_numbers: [n IN f.lits WHERE n <> 0 AND n <> 1]
  } AS evidence
---
A formula cell contains literal numbers other than 0 and 1 inside its arithmetic expression. When that formula sits on the path to a final total, key assumptions such as rates, unit costs, or markups are buried inside the formula text instead of visible input cells. Repeated literals across cells are especially risky because updating one copy easily misses the others. Move each assumption into a labelled input cell and reference it from the formula.
