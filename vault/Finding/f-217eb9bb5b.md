---
type: Finding
name: "f-217eb9bb5b"
kind: "input_ignored"
cell: "Page 2!AM15"
label: "TW Halley"
detail: "AM15 holds 10, but AN15 uses a typed-in 1000 (x*100) instead, so changing AM15 moves nothing"
evidence_json: "{\"value\": 10.0, \"typed_number\": 1000.0, \"relation\": \"x*100\", \"used_instead_in\": \"Page 2!AN15\"}"
totals: ["July!AC16", "July!AC53", "July!AC55", "July!AC58", "July!AC59", "July!AD32", "July!AD39", "July!M49", "July!O49", "July!P11", "July!P16", "July!Q11", "July!Q16", "July!R32", "July!R39", "July!S59", "July!Z11", "July!Z16", "Page 2!AN60", "Sheet1!AJ13", "Sheet1!J50", "Sheet1!K50", "Sheet1!Q53", "Sheet1!R53"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/input-ignored]]"
IN_WORKBOOK:
  - "[[Workbook/lynn-blair-000-1-1-pst-144]]"
---
AM15 holds 10, but AN15 uses a typed-in 1000 (x*100) instead, so changing AM15 moves nothing
