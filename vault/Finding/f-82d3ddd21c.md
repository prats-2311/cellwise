---
type: Finding
name: "f-82d3ddd21c"
kind: "input_ignored"
cell: "300 MM Exp West with SJ Lat!N34"
label: "Total Topock Lateral Expansion \u00b7 MMcf/d"
detail: "N34 holds 300, but L34 uses a typed-in 30000 (x*100) instead, so changing N34 moves nothing"
evidence_json: "{\"value\": 300.0, \"typed_number\": 30000.0, \"relation\": \"x*100\", \"used_instead_in\": \"300 MM Exp West with SJ Lat!L34\"}"
totals: ["300 MM Exp West with SJ Lat!L37", "300 MM Exp West with SJ Lat!L49"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/kimberly-watson-000-1-1-pst-94]]"
---
N34 holds 300, but L34 uses a typed-in 30000 (x*100) instead, so changing N34 moves nothing
