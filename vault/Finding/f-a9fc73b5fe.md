---
type: Finding
name: "f-a9fc73b5fe"
kind: "input_ignored"
cell: "El Paso Window Rock Study!I29"
label: "Size (\")"
detail: "I29 holds 0.3, but L29 uses a typed-in 1.3 (1+x) instead, so changing I29 moves nothing"
evidence_json: "{\"value\": 0.3, \"typed_number\": 1.3, \"relation\": \"1+x\", \"used_instead_in\": \"El Paso Window Rock Study!L29\"}"
totals: ["El Paso Window Rock Study!N32"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/darrell-schoolcraft-000-1-1-1-pst-403]]"
---
I29 holds 0.3, but L29 uses a typed-in 1.3 (1+x) instead, so changing I29 moves nothing
