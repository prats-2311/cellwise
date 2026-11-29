---
type: Finding
name: "f-c1504c5cdc"
kind: "input_ignored"
cell: "0104!A12"
label: "DAY"
detail: "A12 holds 6, but L12 uses a typed-in 6 (x) instead, so changing A12 moves nothing"
evidence_json: "{\"value\": 6.0, \"typed_number\": 6.0, \"relation\": \"x\", \"used_instead_in\": \"0104!L12\"}"
totals: ["0104!M12", "0104!M13", "0104!M14", "0104!M15", "0104!M16", "0104!M17", "0104!M18", "0104!M19", "0104!M20", "0104!M21", "0104!M22", "0104!M23", "0104!M24", "0104!M25", "0104!M26", "0104!M27", "0104!M28", "0104!M29", "0104!M30", "0104!M31", "0104!M32", "0104!M33", "0104!M34", "0104!M35", "0104!M36", "0104!M37", "0104!M39"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lindy-donoho-000-1-1-1-pst-182]]"
---
A12 holds 6, but L12 uses a typed-in 6 (x) instead, so changing A12 moves nothing
