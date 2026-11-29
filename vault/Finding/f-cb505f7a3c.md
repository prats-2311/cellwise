---
type: Finding
name: "f-cb505f7a3c"
kind: "input_ignored"
cell: "0110!A12"
label: "DAY"
detail: "A12 holds 6, but L12 uses a typed-in 6 (x) instead, so changing A12 moves nothing"
evidence_json: "{\"value\": 6.0, \"typed_number\": 6.0, \"relation\": \"x\", \"used_instead_in\": \"0110!L12\"}"
totals: ["0110!M12", "0110!M13", "0110!M14", "0110!M15", "0110!M16", "0110!M17", "0110!M18", "0110!M19", "0110!M20", "0110!M21", "0110!M22", "0110!M23", "0110!M24", "0110!M25", "0110!M26", "0110!M27", "0110!M28", "0110!M29", "0110!M30", "0110!M31", "0110!M32", "0110!M33", "0110!M34", "0110!M35", "0110!M36", "0110!M37", "0110!M39"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lindy-donoho-000-1-1-1-pst-182]]"
---
A12 holds 6, but L12 uses a typed-in 6 (x) instead, so changing A12 moves nothing
