---
type: Finding
name: "f-e67d0f5eea"
kind: "input_ignored"
cell: "Cash Flow!T15"
label: "T15"
detail: "T15 holds 11, but I15 uses a typed-in 12 (1+x) instead, so changing T15 moves nothing"
evidence_json: "{\"value\": 11.0, \"typed_number\": 12.0, \"relation\": \"1+x\", \"used_instead_in\": \"Cash Flow!I15\"}"
totals: ["Cash Flow!L271", "Cash Flow!O15", "Cash Flow!O16", "Cash Flow!O17", "Cash Flow!O18", "Cash Flow!O19", "Cash Flow!O20", "Cash Flow!O21", "Cash Flow!O22", "Cash Flow!O23", "Cash Flow!O271", "Cash Flow!Q16", "Cash Flow!Q17", "Cash Flow!Q18", "Cash Flow!Q19", "Cash Flow!Q20", "Cash Flow!Q21", "Cash Flow!Q22", "Cash Flow!Q23", "Cash Flow!Q24", "Cash Flow!Q25", "Cash Flow!Q26", "Cash Flow!Q27", "Cash Flow!Q28", "Cash Flow!Q29", "Cash Flow!Q30", "Cash Flow!Q31", "Cash Flow!Q32", "Cash Flow!Q33", "Cash Flow!Q34", "Cash Flow!Q35", "Cash Flow!R15", "Cash Flow!R16", "Cash Flow!R17", "Cash Flow!R18", "Cash Flow!R19", "Cash Flow!R20", "Cash Flow!R21", "Cash Flow!R22", "Cash Flow!R23", "Cash Flow!R24", "Cash Flow!R25", "Cash Flow!R26", "Cash Flow!R27", "Cash Flow!R28", "Cash Flow!R29", "Cash Flow!R30", "Cash Flow!R31"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/darron-c-giron-002-1-1-1-pst-167]]"
---
T15 holds 11, but I15 uses a typed-in 12 (1+x) instead, so changing T15 moves nothing
