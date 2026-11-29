---
type: Finding
name: "f-fcd78086ec"
kind: "input_ignored"
cell: "Sta. #2 Disch. 42\" ML Repl!I123"
label: "I17 \u00b7 Size (\")"
detail: "I123 holds 30, but L123 uses a typed-in 30 (x) instead, so changing I123 moves nothing"
evidence_json: "{\"value\": 30.0, \"typed_number\": 30.0, \"relation\": \"x\", \"used_instead_in\": \"Sta. #2 Disch. 42\\\" ML Repl!L123\"}"
totals: ["Sta. #2 Disch. 42\" ML Repl!L129"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/kevin-hyatt-000-1-1-pst-144]]"
---
I123 holds 30, but L123 uses a typed-in 30 (x) instead, so changing I123 moves nothing
