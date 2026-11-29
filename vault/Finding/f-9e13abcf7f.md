---
type: Finding
name: "f-9e13abcf7f"
kind: "input_ignored"
cell: "0103!A11"
label: "DAY"
detail: "A11 holds 5, but L11 uses a typed-in 6 (1+x) instead, so changing A11 moves nothing"
evidence_json: "{\"value\": 5.0, \"typed_number\": 6.0, \"relation\": \"1+x\", \"used_instead_in\": \"0103!L11\"}"
totals: ["0103!M11", "0103!M12", "0103!M13", "0103!M14", "0103!M15", "0103!M16", "0103!M17", "0103!M18", "0103!M19", "0103!M20", "0103!M21", "0103!M22", "0103!M23", "0103!M24", "0103!M25", "0103!M26", "0103!M27", "0103!M28", "0103!M29", "0103!M30", "0103!M31", "0103!M32", "0103!M33", "0103!M34", "0103!M35", "0103!M36", "0103!M37", "0103!M39"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lindy-donoho-000-1-1-1-pst-182]]"
---
A11 holds 5, but L11 uses a typed-in 6 (1+x) instead, so changing A11 moves nothing
