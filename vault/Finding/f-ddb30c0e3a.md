---
type: Finding
name: "f-ddb30c0e3a"
kind: "near_miss_number"
cell: "Sheet1!K54"
label: "ENE  8/1/05   149389 \u00b7 TAX VALUE"
detail: "K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)"
evidence_json: "{\"direction\": \"column\", \"expected\": 0.5995, \"formula\": \"J54*0.5895\", \"neighbour_formulas\": [\"J53*0.5995\", \"J55*0.5995\"], \"neighbours\": [\"Sheet1!K53\", \"Sheet1!K55\"], \"used\": 0.5895}"
totals: ["Sheet1!K154", "Sheet1!K155", "Sheet1!M130", "Sheet1!N103", "Sheet1!N104", "Sheet1!N106", "Sheet1!N108", "Sheet1!N110", "Sheet1!N113", "Sheet1!N137", "Sheet1!N138", "Sheet1!N140", "Sheet1!N142", "Sheet1!N144", "Sheet1!N150"]
review: unreviewed
review_note: ""
FOUND_BY:
  - "[[Smell/near-miss-number]]"
IN_WORKBOOK:
  - "[[Workbook/scott-neal-000-1-1-pst-692]]"
---
K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
