---
type: Finding
name: "f-ea5c20cb11"
kind: "input_ignored"
cell: "Sta. #2 Disch. 42\" ML Repl!I30"
label: "I17 \u00b7 Size (\")"
detail: "I30 holds 30, but L30 uses a typed-in 30 (x) instead, so changing I30 moves nothing"
evidence_json: "{\"value\": 30.0, \"typed_number\": 30.0, \"relation\": \"x\", \"used_instead_in\": \"Sta. #2 Disch. 42\\\" ML Repl!L30\"}"
totals: ["Sta. #2 Disch. 42\" ML Repl!L36"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/kevin-hyatt-000-1-1-pst-144]]"
---
I30 holds 30, but L30 uses a typed-in 30 (x) instead, so changing I30 moves nothing
