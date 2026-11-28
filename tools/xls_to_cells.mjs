// Convert a workbook SheetJS can read (legacy .xls included) into Cellwise's cells.json.
// Usage: node tools/xls_to_cells.mjs <workbook> <out.json>
// Python never needs this: .xlsx loads with openpyxl, and shipped examples are pre-converted.
import fs from 'node:fs';
import crypto from 'node:crypto';
import path from 'node:path';
import XLSX from 'xlsx';

const [src, out] = process.argv.slice(2);
if (!src || !out) {
  console.error('usage: node tools/xls_to_cells.mjs <workbook> <out.json>');
  process.exit(2);
}
const bytes = fs.readFileSync(src);
const wb = XLSX.read(bytes, { type: 'buffer', cellFormula: true });
const cells = [];
for (const sheet of wb.SheetNames) {
  const ws = wb.Sheets[sheet];
  for (const addr of Object.keys(ws)) {
    if (addr.startsWith('!')) continue;
    const c = ws[addr];
    cells.push({
      sheet,
      addr,
      formula: c.f ?? null,
      value: typeof c.v === 'number' || typeof c.v === 'string' || typeof c.v === 'boolean' ? c.v : null,
    });
  }
}
const doc = {
  workbook: {
    name: path.basename(src),
    source_sha256: crypto.createHash('sha256').update(bytes).digest('hex'),
    sheets: wb.SheetNames,
  },
  cells,
};
fs.writeFileSync(out, JSON.stringify(doc, null, 1));
console.error(`${cells.length} cells -> ${out}`);
