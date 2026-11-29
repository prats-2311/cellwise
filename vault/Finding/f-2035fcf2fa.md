---
type: Finding
name: "f-2035fcf2fa"
kind: "near_miss_number"
cell: "Sheet1!K53"
label: "ENE  8/1/05   149389 \u00b7 TAX VALUE"
detail: "K53 uses 0.5895 where K52 and K54 above and below both use 0.5995 (J52*0.5995 / J54*0.5995)"
evidence_json: "{\"direction\": \"column\", \"expected\": 0.5995, \"formula\": \"J53*0.5895\", \"neighbour_formulas\": [\"J52*0.5995\", \"J54*0.5995\"], \"neighbours\": [\"Sheet1!K52\", \"Sheet1!K54\"], \"used\": 0.5895}"
totals: ["Sheet1!K153", "Sheet1!K154", "Sheet1!M129", "Sheet1!N102", "Sheet1!N103", "Sheet1!N105", "Sheet1!N107", "Sheet1!N109", "Sheet1!N112", "Sheet1!N136", "Sheet1!N137", "Sheet1!N139", "Sheet1!N141", "Sheet1!N143", "Sheet1!N149"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/near-miss-number]]"
IN_WORKBOOK:
  - "[[Workbook/scott-neal-000-1-1-pst-834]]"
---
K53 uses 0.5895 where K52 and K54 above and below both use 0.5995 (J52*0.5995 / J54*0.5995)
