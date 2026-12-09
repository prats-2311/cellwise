# Redactions

Made after the runs, on 2026-12-09, so that the repository carries no personal contact details.

| File | Cells | What was there | Now |
|---|---|---|---|
| `eval/workbooks/shelley_corman_000_1_1.pst.70.cells.json` | `MORNING MEETING!H51`, `MORNING MEETING!C52` | a work phone number and a pager number | `[phone number redacted]`, `[pager number redacted]` |
| `eval/runs/F3-04/A-1.json` to `A-3.json`, `eval/runs-2/F3-04/A-1.json` and `A-2.json` | the same two cells, inside the workbook text the model read | the same numbers | the same placeholders |

Neither cell is part of any task's question or ground truth (task F3-04 concerns a different cell), and no score or result changes: `eval/run.py --summarize` reproduces the results files. The original values remain in the public Enron spreadsheet corpus.
