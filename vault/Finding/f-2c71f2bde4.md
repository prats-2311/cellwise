---
type: Finding
name: "f-2c71f2bde4"
kind: "input_ignored"
cell: "Sheet1!A15"
label: "PMT #"
detail: "A15 holds 11, but C15 uses a typed-in 12 (1+x) instead, so changing A15 moves nothing"
evidence_json: "{\"value\": 11.0, \"typed_number\": 12.0, \"relation\": \"1+x\", \"used_instead_in\": \"Sheet1!C15\"}"
totals: ["Sheet1!E64", "Sheet1!F64", "Sheet1!G64"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/darron-c-giron-002-1-1-1-pst-152]]"
---
A15 holds 11, but C15 uses a typed-in 12 (1+x) instead, so changing A15 moves nothing
