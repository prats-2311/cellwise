---
type: Finding
name: "f-520cfdfcb5"
kind: "input_ignored"
cell: "0105!A12"
label: "DAY"
detail: "A12 holds 6, but L12 uses a typed-in 6 (x) instead, so changing A12 moves nothing"
evidence_json: "{\"value\": 6.0, \"typed_number\": 6.0, \"relation\": \"x\", \"used_instead_in\": \"0105!L12\"}"
totals: ["0105!M12", "0105!M13", "0105!M14", "0105!M15", "0105!M16", "0105!M17", "0105!M18", "0105!M19", "0105!M20", "0105!M21", "0105!M22", "0105!M23", "0105!M24", "0105!M25", "0105!M26", "0105!M27", "0105!M28", "0105!M29", "0105!M30", "0105!M31", "0105!M32", "0105!M33", "0105!M34", "0105!M35", "0105!M36", "0105!M37", "0105!M39"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lindy-donoho-000-1-1-1-pst-182]]"
---
A12 holds 6, but L12 uses a typed-in 6 (x) instead, so changing A12 moves nothing
