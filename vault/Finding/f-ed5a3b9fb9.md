---
type: Finding
name: "f-ed5a3b9fb9"
kind: "input_ignored"
cell: "Cost Estimate Summary!P23"
label: "Total San Juan Expansion \u00b7 MMcf/d"
detail: "P23 holds 1630, but N23 uses a typed-in 1630 (x) instead, so changing P23 moves nothing"
evidence_json: "{\"value\": 1630.0, \"typed_number\": 1630.0, \"relation\": \"x\", \"used_instead_in\": \"Cost Estimate Summary!N23\"}"
totals: ["Cost Estimate Summary!N23"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/kevin-hyatt-000-1-1-pst-168]]"
---
P23 holds 1630, but N23 uses a typed-in 1630 (x) instead, so changing P23 moves nothing
