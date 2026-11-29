---
type: Finding
name: "f-7c0fdd496d"
kind: "input_ignored"
cell: "Sta. #2 Disch. 42\" ML Repl!I61"
label: "I17 \u00b7 Size (\")"
detail: "I61 holds 30, but L61 uses a typed-in 30 (x) instead, so changing I61 moves nothing"
evidence_json: "{\"value\": 30.0, \"typed_number\": 30.0, \"relation\": \"x\", \"used_instead_in\": \"Sta. #2 Disch. 42\\\" ML Repl!L61\"}"
totals: ["Sta. #2 Disch. 42\" ML Repl!L67"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/kevin-hyatt-000-1-1-pst-144]]"
---
I61 holds 30, but L61 uses a typed-in 30 (x) instead, so changing I61 moves nothing
