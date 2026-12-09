import fs from 'node:fs';
import path from 'node:path';
import * as XLSX from '../../web/vendor/xlsx.mjs';  // the copy the page itself uses
import { buildWorkbook } from '../../web/parse.js';

const [src] = process.argv.slice(2);
if (!src) {
  console.error('usage: node tests/js/build_graph.mjs <cells.json or workbook>');
  process.exit(2);
}

let input;
if (src.toLowerCase().endsWith('.json')) {
  const doc = JSON.parse(fs.readFileSync(src, 'utf8'));
  input = {
    name: doc.workbook.name,
    sheets: doc.workbook.sheets,
    cells: doc.cells,
  };
} else {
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
  input = {
    name: path.basename(src),
    sheets: wb.SheetNames,
    cells,
  };
}

const out = buildWorkbook(input);
process.stdout.write(JSON.stringify({ cells: out.cells, edges: out.edges }));
