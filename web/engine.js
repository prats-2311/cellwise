// Shared by the page's views: build a workbook into a Relate graph, run the vault's checks, read files.
import { buildWorkbook } from './parse.js';

export const XLSX_URL = new URL('vendor/xlsx.mjs', import.meta.url).href;
export const CREATE_CELLS = `
UNWIND $rows AS r
CREATE (:Cell {
  key: r.key, sheet: r.sheet, addr: r.addr, row: r.row, col: r.col,
  formula: r.formula, num: toFloat(r.num), text: r.text,
  lits: [x IN r.lits | toFloat(x)], row_label: r.row_label, col_label: r.col_label,
  sig: r.sig, msig: r.msig
})
`;

export const CREATE_EDGES = `
UNWIND $rows AS r
MATCH (a:Cell {key: r.src}), (b:Cell {key: r.dst})
CREATE (a)-[:FEEDS]->(b)
`;

export const REL_ORDER = { x: 0, '1+x': 1, '1-x': 2, 'x*100': 3, 'x/100': 4 };
export const DIR_ORDER = { row: 0, column: 1 };
export const KNOWN_CLASSES = new Set(['input_ignored', 'hardcoded_on_path', 'inconsistent_formula', 'near_miss_number', 'range_stops_short']);

let xlsxPromise = null;
export function getXlsx() {
  if (!xlsxPromise) xlsxPromise = import(XLSX_URL);
  return xlsxPromise;
}

export function fmtRawNum(n) {
  if (n === null || n === undefined) return '';
  return Number.isInteger(n) ? String(n) : String(Number(n));
}

export function exec(db, cypher, params = null) {
  const raw = db.execute(cypher, params ? JSON.stringify(params) : null);
  const res = JSON.parse(raw);
  if (res.error) {
    throw new Error(typeof res.error === 'string' ? res.error : JSON.stringify(res.error));
  }
  return res.rows || [];
}

export function buildGraph(db, cells, edges) {
  const BATCH = 2000;
  for (let i = 0; i < cells.length; i += BATCH) {
    exec(db, CREATE_CELLS, { rows: cells.slice(i, i + BATCH) });
  }
  exec(db, 'CREATE INDEX cell_key IF NOT EXISTS FOR (c:Cell) ON (c.key)');
  for (let i = 0; i < edges.length; i += BATCH) {
    exec(db, CREATE_EDGES, { rows: edges.slice(i, i + BATCH) });
  }
}

export function runSmells(db, smells, cellMap) {
  const byCell = new Map();
  const addProblem = (cellKey, prob) => {
    if (!byCell.has(cellKey)) byCell.set(cellKey, []);
    byCell.get(cellKey).push(prob);
  };

  for (const smell of smells) {
    const rows = exec(db, smell.query);
    if (smell.kind === 'input_ignored') {
      const grouped = new Map();
      for (const r of rows) {
        if (!grouped.has(r.cell)) grouped.set(r.cell, []);
        grouped.get(r.cell).push(r);
      }
      for (const [cellKey, cands] of grouped.entries()) {
        cands.sort((a, b) => {
          const ea = a.evidence;
          const eb = b.evidence;
          return (ea.col - eb.col) || (ea.lit_idx - eb.lit_idx) ||
            ((REL_ORDER[ea.relation] ?? 99) - (REL_ORDER[eb.relation] ?? 99));
        });
        const ev = cands[0].evidence;
        addProblem(cellKey, {
          kind: smell.kind,
          title: smell.title,
          detail: `holds ${fmtRawNum(ev.value)}, but ${addrOf(ev.used_instead_in)} uses a typed-in ${fmtRawNum(ev.typed_number)} (${ev.relation})`,
        });
      }
    } else if (smell.kind === 'hardcoded_on_path') {
      const seen = new Set();
      for (const r of rows) {
        if (seen.has(r.cell)) continue;
        seen.add(r.cell);
        const nums = (r.evidence.typed_numbers || []).map(fmtRawNum).join(', ');
        const f = cellMap.get(r.cell)?.formula || '';
        addProblem(r.cell, {
          kind: smell.kind,
          title: smell.title,
          detail: `typed-in ${nums} inside =${f}`,
        });
      }
    } else if (smell.kind === 'inconsistent_formula') {
      const grouped = new Map();
      for (const r of rows) {
        if (!grouped.has(r.cell)) grouped.set(r.cell, []);
        grouped.get(r.cell).push(r);
      }
      for (const [cellKey, cands] of grouped.entries()) {
        cands.sort((a, b) => (DIR_ORDER[a.evidence.direction] ?? 99) - (DIR_ORDER[b.evidence.direction] ?? 99));
        const ev = cands[0].evidence;
        const [a, b] = ev.neighbours;
        const [fa, fb] = ev.neighbour_formulas;
        addProblem(cellKey, {
          kind: smell.kind,
          title: smell.title,
          detail: `uses =${ev.formula}, whereas ${addrOf(a)} and ${addrOf(b)} follow ${fa} / ${fb}`,
        });
      }
    } else if (smell.kind === 'near_miss_number') {
      const grouped = new Map();
      for (const r of rows) {
        if (!grouped.has(r.cell)) grouped.set(r.cell, []);
        grouped.get(r.cell).push(r);
      }
      for (const [cellKey, cands] of grouped.entries()) {
        cands.sort((a, b) => (DIR_ORDER[a.evidence.direction] ?? 99) - (DIR_ORDER[b.evidence.direction] ?? 99));
        const ev = cands[0].evidence;
        const [a, b] = ev.neighbours;
        addProblem(cellKey, {
          kind: smell.kind,
          title: smell.title,
          detail: `uses ${fmtRawNum(ev.used)} where ${addrOf(a)} and ${addrOf(b)} both use ${fmtRawNum(ev.expected)}`,
        });
      }
    } else if (smell.kind === 'range_stops_short') {
      // the unread numbers running on from either end of the range, nearest first, with no gap
      const seen = new Set();
      for (const r of rows) {
        const ev = r.evidence;
        const at = new Map((ev.outside || []).map((o) => [o.row, o.key]));
        const below = [], above = [];
        for (let row = ev.bottom_row + 1; at.has(row); row++) below.push(at.get(row));
        for (let row = ev.top_row - 1; at.has(row); row--) above.unshift(at.get(row));
        const skipped = [...above, ...below];
        const range = `${addrOf(ev.top)}:${addrOf(ev.bottom)}`;
        if (!skipped.length || !(ev.formula || '').replaceAll('$', '').includes(range) || seen.has(r.cell + range)) continue;
        seen.add(r.cell + range);
        const first = addrOf(skipped[0]), last = addrOf(skipped[skipped.length - 1]);
        const span = first === last ? `${first} next to it holds a number` : `${first}:${last} next to it hold numbers`;
        addProblem(r.cell, { kind: smell.kind, title: smell.title, detail: `=${ev.formula} reads ${range}, but ${span} no formula reads` });
      }
    } else {
      const seen = new Set();
      for (const r of rows) {
        if (seen.has(r.cell)) continue;
        seen.add(r.cell);
        addProblem(r.cell, { kind: smell.kind, title: smell.title, detail: smell.title });
      }
    }
  }
  return byCell;
}

export async function parseWorkbookBuffer(fileName, buffer) {
  if (fileName.toLowerCase().endsWith('.json')) {
    const text = new TextDecoder().decode(buffer);
    const doc = JSON.parse(text);
    if (!doc || !Array.isArray(doc.cells)) {
      throw new Error('Expected a JSON workbook with a cells array');
    }
    const sheets = doc.workbook?.sheets?.length
      ? doc.workbook.sheets
      : [...new Set(doc.cells.map((c) => c.sheet))];
    return buildWorkbook({ name: doc.workbook?.name || fileName, sheets, cells: doc.cells, saved: doc.workbook?.saved || null });
  }
  const XLSX = await getXlsx();
  const wb = XLSX.read(new Uint8Array(buffer), { type: 'array', cellFormula: true });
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
  const modified = wb.Props?.ModifiedDate ? new Date(wb.Props.ModifiedDate) : null;  // when the file was last saved, from its own properties
  return buildWorkbook({ name: fileName, sheets: wb.SheetNames, cells, saved: modified && !isNaN(modified) ? modified.toISOString() : null });
}


export function addrOf(key) {
  const idx = key.indexOf('!');
  return idx >= 0 ? key.slice(idx + 1) : key;
}
