# Cellwise Corpus Audit

- Date: `2026-11-29T17:54:11+00:00` | Git SHA: `d7f44ef` | `relate-db`: `1.4.0`
- Source: `data/cache/enron-nuix/cells` (SheetJS/enron_xls nuix/ @ 5b73fc3 (CC0-1.0))
- Workbooks: 616 total · 599 ok · 309 with formulas · 0 load_error · 0 risks_error · 17 timeout

| Smell | Findings | Workbooks |
|---|---:|---:|
| `input_ignored` | 70 | 19 |
| `hardcoded_on_path` | 20069 | 232 |
| `inconsistent_formula` | 1098 | 65 |
| `near_miss_number` | 28 | 28 |

## Sample Findings

- `scott_neal_000_1_1.pst.685.cells.json` · `Sheet1!K57` · K57 uses 0.5895 where K56 and K58 above and below both use 0.5995 (J56*0.5995 / J58*0.5995)
- `scott_neal_000_1_1.pst.686.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.687.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.689.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.690.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.691.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.692.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.693.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.694.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.695.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
- `scott_neal_000_1_1.pst.696.cells.json` · `Sheet1!K57` · K57 uses 0.5895 where K56 and K58 above and below both use 0.5995 (J56*0.5995 / J58*0.5995)
- `scott_neal_000_1_1.pst.697.cells.json` · `Sheet1!K57` · K57 uses 0.5895 where K56 and K58 above and below both use 0.5995 (J56*0.5995 / J58*0.5995)
- `scott_neal_000_1_1.pst.700.cells.json` · `Sheet1!K57` · K57 uses 0.5895 where K56 and K58 above and below both use 0.5995 (J56*0.5995 / J58*0.5995)
- `scott_neal_000_1_1.pst.701.cells.json` · `Sheet1!K56` · K56 uses 0.5895 where K55 and K57 above and below both use 0.5995 (J55*0.5995 / J57*0.5995)
- `scott_neal_000_1_1.pst.702.cells.json` · `Sheet1!K54` · K54 uses 0.5895 where K53 and K55 above and below both use 0.5995 (J53*0.5995 / J55*0.5995)
