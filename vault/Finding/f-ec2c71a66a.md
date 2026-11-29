---
type: Finding
name: "f-ec2c71a66a"
kind: "input_ignored"
cell: "0110!A11"
label: "DAY"
detail: "A11 holds 5, but L11 uses a typed-in 6 (1+x) instead, so changing A11 moves nothing"
evidence_json: "{\"value\": 5.0, \"typed_number\": 6.0, \"relation\": \"1+x\", \"used_instead_in\": \"0110!L11\"}"
totals: ["0110!M11", "0110!M12", "0110!M13", "0110!M14", "0110!M15", "0110!M16", "0110!M17", "0110!M18", "0110!M19", "0110!M20", "0110!M21", "0110!M22", "0110!M23", "0110!M24", "0110!M25", "0110!M26", "0110!M27", "0110!M28", "0110!M29", "0110!M30", "0110!M31", "0110!M32", "0110!M33", "0110!M34", "0110!M35", "0110!M36", "0110!M37", "0110!M39"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lindy-donoho-000-1-1-1-pst-182]]"
---
A11 holds 5, but L11 uses a typed-in 6 (1+x) instead, so changing A11 moves nothing
