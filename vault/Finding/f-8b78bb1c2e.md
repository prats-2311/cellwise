---
type: Finding
name: "f-8b78bb1c2e"
kind: "input_ignored"
cell: "Sta. #2 Disch. 42\" ML Repl!I32"
label: "Size (\")"
detail: "I32 holds 24, but L32 uses a typed-in 24 (x) instead, so changing I32 moves nothing"
evidence_json: "{\"value\": 24.0, \"typed_number\": 24.0, \"relation\": \"x\", \"used_instead_in\": \"Sta. #2 Disch. 42\\\" ML Repl!L32\"}"
totals: ["Sta. #2 Disch. 42\" ML Repl!L36"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/kevin-hyatt-000-1-1-pst-144]]"
---
I32 holds 24, but L32 uses a typed-in 24 (x) instead, so changing I32 moves nothing
