# Spike scripts (2026-11-29)

Exploration from the day-1 spike, kept for transparency. Not part of the product; paths assume the original scratch layout.

- `parse.js`: parse Enron .xls files with SheetJS and count hard-codes on paths to totals
- `export.js`: export one workbook as nodes/edges CSV for `LOAD CSV`
- `wasm-test.mjs`: load a workbook graph into `@relate/relate-wasm` under Node and run the impact query
