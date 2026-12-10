const RANGE_CAP = 5000;

const REF_RE = /(?:(?:'(?<qsheet>[^']+)'|(?<sheet>[A-Za-z0-9_.\[\]]+))!)?(?<ac1>\$?)(?<c1>[A-Z]{1,3})(?<ar1>\$?)(?<r1>\d+)(?::(?<ac2>\$?)(?<c2>[A-Z]{1,3})(?<ar2>\$?)(?<r2>\d+))?(?![A-Za-z0-9_(])/g;
const FUNC_RE = /[A-Z][A-Z0-9.]*\(/g;
const LITERAL_RE = /(?<=[*/+\-^])\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?=[*/+\-^])/g;
const CELL_ADDR_RE = /^\$?([A-Z]{1,3})\$?(\d+)$/;
const NUM_IN_SIG_RE = /(?<![A-Za-z\]\[])\d+(?:\.\d+)?/g;
const ROWCOL_RE = /^([A-Z]+)(\d+)$/;
const ALNUM_OR_US = /[\p{L}\p{N}_]/u;
const HAS_LETTER = /\p{L}/u;

export function colToNum(col) {
  let n = 0;
  for (let i = 0; i < col.length; i++) {
    n = n * 26 + (col.charCodeAt(i) - 64);
  }
  return n;
}

export function numToCol(n) {
  let s = '';
  let v = n;
  while (v) {
    const m = (v - 1) % 26;
    v = Math.floor((v - 1) / 26);
    s = String.fromCharCode(65 + m) + s;
  }
  return s;
}

export function pyFloatRepr(x) {
  if (Number.isNaN(x)) return 'nan';
  if (Object.is(x, -0)) return '-0.0';
  if (x === 0) return '0.0';
  if (x === Infinity) return 'inf';
  if (x === -Infinity) return '-inf';

  const sign = x < 0 ? '-' : '';
  const ax = Math.abs(x);
  const expStr = ax.toExponential();
  const eIdx = expStr.indexOf('e');
  const mantissa = expStr.slice(0, eIdx);
  const expVal = Number(expStr.slice(eIdx + 1));

  if (expVal < -4 || expVal >= 16) {
    const eSign = expVal >= 0 ? '+' : '-';
    const eDigits = String(Math.abs(expVal)).padStart(2, '0');
    return `${sign}${mantissa}e${eSign}${eDigits}`;
  }

  let fixed = String(ax);
  if (!fixed.includes('.')) fixed += '.0';
  return `${sign}${fixed}`;
}

export function parseFormula(formula, sheet, sheetsSet) {
  const refs = [];
  const literals = [];
  let capped = false;

  const text = formula.replace(/"[^"]*"/g, '""');
  const blanked = text.split('');

  for (const m of text.matchAll(REF_RE)) {
    const idx = m.index;
    if (idx > 0 && ALNUM_OR_US.test(text[idx - 1])) continue;
    const refSheet = m.groups.qsheet ?? m.groups.sheet ?? null;
    for (let i = idx; i < idx + m[0].length; i++) {
      blanked[i] = ' ';
    }
    if (refSheet !== null && !sheetsSet.has(refSheet)) continue;
    const target = refSheet ?? sheet;
    const c1 = colToNum(m.groups.c1);
    const r1 = Number(m.groups.r1);
    if (m.groups.c2) {
      const c2 = colToNum(m.groups.c2);
      const r2 = Number(m.groups.r2);
      const size = (Math.abs(c2 - c1) + 1) * (Math.abs(r2 - r1) + 1);
      if (size > RANGE_CAP) {
        capped = true;
        continue;
      }
      const cMin = Math.min(c1, c2);
      const cMax = Math.max(c1, c2);
      const rMin = Math.min(r1, r2);
      const rMax = Math.max(r1, r2);
      for (let c = cMin; c <= cMax; c++) {
        for (let r = rMin; r <= rMax; r++) {
          refs.push([target, `${numToCol(c)}${r}`]);
        }
      }
    } else {
      refs.push([target, `${m.groups.c1}${m.groups.r1}`]);
    }
  }

  const rest = blanked.join('').replace(FUNC_RE, (s) => ' '.repeat(s.length));
  for (const m of rest.matchAll(LITERAL_RE)) {
    literals.push(Number(m[1] ?? m[2]));
  }
  return { refs, literals, capped };
}

function rcPart(colStr, rowStr, absC, absR, baseCol, baseRow) {
  const r = Number(rowStr);
  const c = colToNum(colStr);
  const rPart = absR ? `R${r}` : (r === baseRow ? 'R' : `R[${r - baseRow}]`);
  const cPart = absC ? `C${c}` : (c === baseCol ? 'C' : `C[${c - baseCol}]`);
  return `${rPart}${cPart}`;
}

export function toR1C1(formula, addr) {
  const mAddr = CELL_ADDR_RE.exec(addr);
  if (!mAddr) throw new Error(`invalid cell address: ${addr}`);
  const baseCol = colToNum(mAddr[1]);
  const baseRow = Number(mAddr[2]);
  const masked = formula.replace(/"[^"]*"/g, (s) => '"' + ' '.repeat(s.length - 2) + '"');
  const parts = [];
  let pos = 0;

  for (const m of masked.matchAll(REF_RE)) {
    const idx = m.index;
    if (idx > 0 && ALNUM_OR_US.test(masked[idx - 1])) continue;
    parts.push(formula.slice(pos, idx));
    let prefix = '';
    if (m.groups.qsheet !== undefined) {
      prefix = `'${m.groups.qsheet}'!`;
    } else if (m.groups.sheet !== undefined) {
      prefix = `${m.groups.sheet}!`;
    }
    const startRc = rcPart(
      m.groups.c1,
      m.groups.r1,
      Boolean(m.groups.ac1),
      Boolean(m.groups.ar1),
      baseCol,
      baseRow
    );
    if (m.groups.c2) {
      const endRc = rcPart(
        m.groups.c2,
        m.groups.r2,
        Boolean(m.groups.ac2),
        Boolean(m.groups.ar2),
        baseCol,
        baseRow
      );
      parts.push(`${prefix}${startRc}:${endRc}`);
    } else {
      parts.push(`${prefix}${startRc}`);
    }
    pos = idx + m[0].length;
  }
  parts.push(formula.slice(pos));
  return parts.join('');
}

export function maskNumbers(sig) {
  return sig.replace(NUM_IN_SIG_RE, '#');
}

function cellSig(formula, addr, num) {
  if (formula) return toR1C1(formula, addr);
  if (num !== null && num !== undefined) return '=' + pyFloatRepr(num);
  return '';
}

function posOf(addr) {
  const m = ROWCOL_RE.exec(addr);
  return m ? [Number(m[2]), colToNum(m[1])] : [0, 0];
}

function isLabel(value) {
  return typeof value === 'string' && value.trim().length >= 2 && HAS_LETTER.test(value);
}

function attachLabels(cellsMap) {
  const bySheet = new Map();
  for (const cell of cellsMap.values()) {
    if (!bySheet.has(cell.sheet)) bySheet.set(cell.sheet, []);
    const [r, c] = posOf(cell.addr);
    bySheet.get(cell.sheet).push({ r, c, cell });
  }
  for (const grid of bySheet.values()) {
    const texts = [];
    for (const entry of grid) {
      if (!entry.cell.formula && isLabel(entry.cell.value)) {
        texts.push(entry);
      }
    }
    for (const { r: row, c: col, cell } of grid) {
      let bestLeftCol = -Infinity;
      let bestLeftVal = null;
      let bestAboveRow = -Infinity;
      let bestAboveVal = null;
      for (const t of texts) {
        if (t.r === row && t.c < col && t.c > bestLeftCol) {
          bestLeftCol = t.c;
          bestLeftVal = t.cell.value;
        }
        if (t.c === col && t.r < row && t.r > bestAboveRow) {
          bestAboveRow = t.r;
          bestAboveVal = t.cell.value;
        }
      }
      cell.row_label = bestLeftVal !== null ? bestLeftVal.trim() : null;
      cell.col_label = bestAboveVal !== null ? bestAboveVal.trim() : null;
    }
  }
}

export function buildWorkbook({ name, sheets, cells: rawCells, saved = null }) {
  const sheetList = sheets && sheets.length ? [...sheets] : [...new Set(rawCells.map((c) => c.sheet))];
  const sheetSet = new Set(sheetList);
  const cellsMap = new Map();

  for (const c of rawCells) {
    const key = `${c.sheet}!${c.addr}`;
    cellsMap.set(key, {
      key,
      sheet: c.sheet,
      addr: c.addr,
      formula: c.formula || null,
      value: c.value === undefined ? null : c.value,
      literals: [],
      row_label: null,
      col_label: null,
    });
  }

  const edges = [];
  const seenEdges = new Set();
  const capped = [];

  for (const cell of [...cellsMap.values()]) {
    if (!cell.formula) continue;
    const parsed = parseFormula(cell.formula, cell.sheet, sheetSet);
    cell.literals = parsed.literals;
    if (parsed.capped) capped.push(cell.key);
    for (const [refSheet, refAddr] of parsed.refs) {
      const src = `${refSheet}!${refAddr}`;
      if (!cellsMap.has(src)) {
        cellsMap.set(src, {
          key: src,
          sheet: refSheet,
          addr: refAddr,
          formula: null,
          value: null,
          literals: [],
          row_label: null,
          col_label: null,
        });
      }
      const ek = `${src}\0${cell.key}`;
      if (!seenEdges.has(ek)) {
        seenEdges.add(ek);
        edges.push({ src, dst: cell.key });
      }
    }
  }

  attachLabels(cellsMap);

  const outCells = [];
  for (const c of cellsMap.values()) {
    const num = typeof c.value === 'number' && !Number.isNaN(c.value) ? c.value : null;
    const [row, col] = posOf(c.addr);
    const sig = cellSig(c.formula, c.addr, num);
    outCells.push({
      key: c.key,
      sheet: c.sheet,
      addr: c.addr,
      row,
      col,
      formula: c.formula || '',
      num,
      text: typeof c.value === 'string' ? c.value : null,
      lits: c.literals,
      sig,
      msig: c.formula ? maskNumbers(sig) : '',
      row_label: c.row_label,
      col_label: c.col_label,
    });
  }

  outCells.sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  edges.sort((a, b) => (
    a.src < b.src ? -1 : a.src > b.src ? 1 : (a.dst < b.dst ? -1 : a.dst > b.dst ? 1 : 0)
  ));

  return {
    workbook: { name, sheets: sheetList, saved },
    cells: outCells,
    edges,
    capped,
  };
}

// What in a formula Cellwise cannot turn into a link: the reason it would miss what the formula reads.
// The twin of untraced() in cellwise/refs.py; tests/test_untraced.py runs both on the same cases.
const APOS_SHEET_RE = /'([^'!]*'[^!]*?)'!\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?/g;
const DYNAMIC_RE = /\b(INDIRECT|OFFSET)\(/gi;
const WHOLE_RE = /(?<![A-Za-z0-9_$])\$?[A-Z]{1,3}:\$?[A-Z]{1,3}(?![A-Za-z0-9_(])|(?<![A-Za-z0-9_$])\$?\d+:\$?\d+(?![0-9])/g;
const NAME_RE = /(?<![A-Za-z0-9_.$#\\])[A-Za-z_\\][A-Za-z0-9_.]*(?![A-Za-z0-9_.(!])/g;
const blank = (s, start, end) => s.slice(0, start) + ' '.repeat(end - start) + s.slice(end);

export function untraced(formula, sheetsSet) {
  let text = (formula || '').replace(/"[^"]*"/g, '""');
  const out = [];
  for (const m of [...text.matchAll(APOS_SHEET_RE)]) {
    out.push(`the sheet '${m[1]}', whose name has an apostrophe`);
    text = blank(text, m.index, m.index + m[0].length);
  }
  if (text.toUpperCase().includes('#REF!')) out.push('a broken reference (#REF!)');
  for (const m of text.matchAll(DYNAMIC_RE)) out.push(`${m[1].toUpperCase()}, which picks its cells only when Excel runs it`);
  for (const m of [...text.matchAll(WHOLE_RE)]) {
    out.push(`the whole-${/[A-Za-z]/.test(m[0].replace(/^\$/, '')[0]) ? 'column' : 'row'} range ${m[0]}`);
    text = blank(text, m.index, m.index + m[0].length);
  }
  for (const m of [...text.matchAll(REF_RE)]) {
    if (m.index > 0 && ALNUM_OR_US.test(text[m.index - 1])) continue;
    const refSheet = m.groups.qsheet ?? m.groups.sheet ?? null;
    if (refSheet !== null && !sheetsSet.has(refSheet)) {
      out.push(refSheet.includes('[') ? `another workbook (${refSheet})` : `a sheet that is not in this file (${refSheet})`);
    }
    text = blank(text, m.index, m.index + m[0].length);
  }
  const rest = text.replace(FUNC_RE, (s) => ' '.repeat(s.length)).replace(/'[^']*'!|[A-Za-z0-9_.[\]]+!/g, ' ');
  for (const m of rest.matchAll(NAME_RE)) {
    if (['TRUE', 'FALSE'].includes(m[0].toUpperCase()) || /^[Ee]$/.test(m[0])) continue;
    out.push(`the name ${m[0]}, defined elsewhere in the workbook`);
  }
  return [...new Set(out)];
}
