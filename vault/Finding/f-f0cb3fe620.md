---
type: Finding
name: "f-f0cb3fe620"
kind: "input_ignored"
cell: "0104!A8"
label: "DAY"
detail: "A8 holds 2, but E8 uses a typed-in 2 (x) instead, so changing A8 moves nothing"
evidence_json: "{\"value\": 2.0, \"typed_number\": 2.0, \"relation\": \"x\", \"used_instead_in\": \"0104!E8\"}"
totals: ["0104!E39"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lindy-donoho-000-1-1-1-pst-182]]"
---
A8 holds 2, but E8 uses a typed-in 2 (x) instead, so changing A8 moves nothing
