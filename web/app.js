import { buildWorkbook } from './parse.js';

const RELATE_URL = new URL('vendor/relate-wasm/relate.js', import.meta.url).href;  // vendored: works offline
const XLSX_URL = new URL('vendor/xlsx.mjs', import.meta.url).href;
const MAX_BROWSER_EDGES = 50000;

const IMPACT_QUERY = `
MATCH p = SHORTEST 1 (c:Cell {key: $key})-[:FEEDS]->+(t:Cell)
WHERE NOT (t)-[:FEEDS]->()
RETURN t.key AS key, t.num AS value, t.row_label AS row_label, t.col_label AS col_label,
       [n IN nodes(p) | n.key] AS path
ORDER BY size(path) DESC, key
LIMIT 200
`;

const CREATE_CELLS = `
UNWIND $rows AS r
CREATE (:Cell {
  key: r.key, sheet: r.sheet, addr: r.addr, row: r.row, col: r.col,
  formula: r.formula, num: toFloat(r.num), text: r.text,
  lits: [x IN r.lits | toFloat(x)], row_label: r.row_label, col_label: r.col_label,
  sig: r.sig, msig: r.msig
})
`;

const CREATE_EDGES = `
UNWIND $rows AS r
MATCH (a:Cell {key: r.src}), (b:Cell {key: r.dst})
CREATE (a)-[:FEEDS]->(b)
`;

const REL_ORDER = { x: 0, '1+x': 1, '1-x': 2, 'x*100': 3, 'x/100': 4 };
const DIR_ORDER = { row: 0, column: 1 };
const KNOWN_CLASSES = new Set(['input_ignored', 'hardcoded_on_path', 'inconsistent_formula', 'near_miss_number']);

let xlsxPromise = null;
function getXlsx() {
  if (!xlsxPromise) xlsxPromise = import(XLSX_URL);
  return xlsxPromise;
}

function addrOf(key) {
  const idx = key.indexOf('!');
  return idx >= 0 ? key.slice(idx + 1) : key;
}

function sheetOf(key) {
  const idx = key.indexOf('!');
  return idx >= 0 ? key.slice(0, idx) : '';
}

function labelOf(rowLabel, colLabel, key) {
  const parts = [rowLabel, colLabel].filter(Boolean);
  return parts.length ? parts.join(' · ') : addrOf(key);
}

function numToCol(n) {
  let s = '';
  let v = n;
  while (v > 0) {
    const m = (v - 1) % 26;
    s = String.fromCharCode(65 + m) + s;
    v = Math.floor((v - 1) / 26);
  }
  return s;
}

function fmtNumber(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return '';
  if (Math.abs(n) >= 1000 || Number.isInteger(n)) {
    return new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format(n);
  }
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 }).format(n);
}

function fmtRawNum(n) {
  if (n === null || n === undefined) return '';
  return Number.isInteger(n) ? String(n) : String(Number(n));
}

function exec(db, cypher, params = null) {
  const raw = db.execute(cypher, params ? JSON.stringify(params) : null);
  const res = JSON.parse(raw);
  if (res.error) {
    throw new Error(typeof res.error === 'string' ? res.error : JSON.stringify(res.error));
  }
  return res.rows || [];
}

function buildGraph(db, cells, edges) {
  const BATCH = 2000;
  for (let i = 0; i < cells.length; i += BATCH) {
    exec(db, CREATE_CELLS, { rows: cells.slice(i, i + BATCH) });
  }
  exec(db, 'CREATE INDEX cell_key IF NOT EXISTS FOR (c:Cell) ON (c.key)');
  for (let i = 0; i < edges.length; i += BATCH) {
    exec(db, CREATE_EDGES, { rows: edges.slice(i, i + BATCH) });
  }
}

function runSmells(db, smells, cellMap) {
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

function showError(title, reason, { allowBack = false } = {}) {
  document.getElementById('loading-box').hidden = true;
  document.getElementById('app-shell').hidden = true;
  const errBox = document.getElementById('error-box');
  errBox.hidden = false;
  document.getElementById('error-title').textContent = title;
  document.getElementById('error-reason').textContent = reason;
  document.getElementById('error-back').hidden = !allowBack;
  document.getElementById('status').textContent = title;
  document.body.dataset.error = reason ? `${title}: ${reason}` : title;
}

function clearError() {
  document.getElementById('error-box').hidden = true;
  delete document.body.dataset.error;
}

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined) continue;
    if (k === 'className') node.className = v;
    else if (k === 'textContent') node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const child of children) {
    if (typeof child === 'string') node.appendChild(document.createTextNode(child));
    else if (child) node.appendChild(child);
  }
  return node;
}

function validateRelativeFileUrl(raw) {
  if (!raw || raw.includes(':') || raw.startsWith('//')) {
    throw new Error(`Only relative, same-origin file paths are allowed (${raw})`);
  }
  return raw;
}

async function parseWorkbookBuffer(fileName, buffer) {
  if (fileName.toLowerCase().endsWith('.json')) {
    const text = new TextDecoder().decode(buffer);
    const doc = JSON.parse(text);
    if (!doc || !Array.isArray(doc.cells)) {
      throw new Error('Expected a JSON workbook with a cells array');
    }
    const sheets = doc.workbook?.sheets?.length
      ? doc.workbook.sheets
      : [...new Set(doc.cells.map((c) => c.sheet))];
    return buildWorkbook({ name: doc.workbook?.name || fileName, sheets, cells: doc.cells });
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
  return buildWorkbook({ name: fileName, sheets: wb.SheetNames, cells });
}

async function main() {
  const params = new URLSearchParams(window.location.search);
  const dataUrl = params.get('data') || 'data/el-paso.json';
  const initialCellParam = params.get('cell');
  const fileParam = params.get('file');

  // The real-sheet section starts folded; a link to it, or a cell or file in the URL, opens it.
  const fold = document.getElementById('workbook-open');
  const openFold = () => { if (fold) fold.open = true; };
  if (initialCellParam !== null || fileParam !== null || params.has('data') || location.hash === '#workbook') openFold();
  window.addEventListener('hashchange', () => { if (location.hash === '#workbook') openFold(); });

  if (fileParam !== null) {
    try {
      validateRelativeFileUrl(fileParam);
    } catch (err) {
      showError(`Couldn't read this file: ${err.message}`, '');
      return;
    }
  }

  const [dataRes, relateRes] = await Promise.allSettled([
    (async () => {
      const resp = await fetch(dataUrl);
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status} fetching ${dataUrl}`);
      }
      const parsed = await resp.json();
      if (!parsed || !Array.isArray(parsed.cells) || !Array.isArray(parsed.edges)) {
        throw new Error('Missing cells or edges array in workbook JSON');
      }
      return parsed;
    })(),
    (async () => {
      const relate = await import(RELATE_URL);
      await relate.default();
      return relate;
    })(),
  ]);

  if (dataRes.status === 'rejected') {
    showError("Couldn't read the workbook data", dataRes.reason?.message || String(dataRes.reason));
    return;
  }
  if (relateRes.status === 'rejected') {
    showError("Couldn't load the graph engine", relateRes.reason?.message || String(relateRes.reason));
    return;
  }

  const relate = relateRes.value;
  const exampleData = dataRes.value;
  const vaultSmells = exampleData.smells || [];

  const legendEl = document.getElementById('legend');
  for (const smell of vaultSmells) {
    const cls = KNOWN_CLASSES.has(smell.kind) ? `kind-${smell.kind}` : 'kind-generic';
    legendEl.appendChild(
      el('span', { className: 'legend-item' }, [
        el('span', { className: `legend-swatch ${cls}` }),
        smell.title,
      ])
    );
  }

  const tabsEl = document.getElementById('sheet-tabs');
  const gridWrap = document.getElementById('grid-wrap');
  const panelEl = document.getElementById('panel');

  const state = {
    db: null,
    data: null,
    cellMap: new Map(),
    feedingKeys: new Set(),
    sheetHasLinks: new Set(),
    problemsByCell: new Map(),
    sheets: [],
    activeSheet: '',
    selectedKey: null,
    bounds: { minRow: 1, maxRow: 1, minCol: 1, maxCol: 1 },
    tdByKey: new Map(),
  };

  function formatCellNumber(cell) {
    if (cell.formula || state.feedingKeys.has(cell.key)) {
      return fmtNumber(cell.num);
    }
    return fmtRawNum(cell.num);
  }

  function renderTabs() {
    if (state.sheets.length <= 1) {
      tabsEl.hidden = true;
      return;
    }
    tabsEl.hidden = false;
    tabsEl.replaceChildren(
      ...state.sheets.map((s) =>
        el('button', {
          type: 'button',
          role: 'tab',
          className: 'sheet-tab',
          'aria-selected': String(s === state.activeSheet),
          textContent: s,
        })
      )
    );
    tabsEl.querySelectorAll('.sheet-tab').forEach((btn, idx) => {
      btn.addEventListener('click', () => {
        if (state.sheets[idx] !== state.activeSheet) {
          state.activeSheet = state.sheets[idx];
          state.selectedKey = null;
          renderTabs();
          renderGrid();
          applyHighlight(new Set(), new Set());
          renderPanelEmpty();
        }
      });
    });
  }

  function renderGrid() {
    state.tdByKey.clear();
    const sheetCells = state.data.cells.filter((c) => c.sheet === state.activeSheet);
    if (!sheetCells.length) {
      gridWrap.replaceChildren(el('p', { className: 'panel-hint', textContent: 'Empty sheet' }));
      return;
    }
    let minRow = Infinity, maxRow = 1, minCol = Infinity, maxCol = 1;
    for (const c of sheetCells) {
      if (c.row > 0 && c.row < minRow) minRow = c.row;
      if (c.row > maxRow) maxRow = c.row;
      if (c.col > 0 && c.col < minCol) minCol = c.col;
      if (c.col > maxCol) maxCol = c.col;
    }
    if (!Number.isFinite(minRow)) minRow = 1;
    if (!Number.isFinite(minCol)) minCol = 1;
    state.bounds = { minRow, maxRow, minCol, maxCol };

    const headCells = [el('th', { className: 'corner', scope: 'col', textContent: '' })];
    for (let c = minCol; c <= maxCol; c++) {
      headCells.push(el('th', { scope: 'col', textContent: numToCol(c) }));
    }
    const thead = el('thead', {}, [el('tr', {}, headCells)]);

    const tbodyRows = [];
    for (let r = minRow; r <= maxRow; r++) {
      const rowCells = [el('th', { className: 'row-head', scope: 'row', textContent: String(r) })];
      for (let c = minCol; c <= maxCol; c++) {
        const colLetters = numToCol(c);
        const addr = `${colLetters}${r}`;
        const key = `${state.activeSheet}!${addr}`;
        const cell = state.cellMap.get(key);
        const probs = state.problemsByCell.get(key) || [];

        const classes = ['cell'];
        let text = '';
        let title = addr;
        if (cell) {
          if (cell.formula) {
            classes.push('has-formula');
            title = `=${cell.formula}`;
          }
          if (cell.num !== null && cell.num !== undefined) {
            classes.push('is-num');
            text = formatCellNumber(cell);
          } else if (cell.text !== null && cell.text !== undefined) {
            text = cell.text;
          } else if (cell.formula) {
            classes.push('no-cached');
            text = '–';
            title = `=${cell.formula} (value not saved in the file)`;
          }
        }

        const td = el('td', {
          className: classes.join(' '),
          'data-addr': addr,
          'data-key': key,
          'data-hover-text': cell && cell.formula ? `${addr} · =${cell.formula}` : addr,
          title,
          tabindex: '-1',
        }, [text]);

        if (probs.length) {
          const seenKinds = new Set();
          const marks = [];
          for (const p of probs) {
            if (seenKinds.has(p.kind)) continue;
            seenKinds.add(p.kind);
            marks.push(el('span', { className: 'problem-dot', 'data-kind': p.kind, title: p.title }));
          }
          td.appendChild(el('span', { className: 'problem-marks' }, marks));
        }

        td.addEventListener('click', () => selectCell(key));
        state.tdByKey.set(key, td);
        rowCells.push(td);
      }
      tbodyRows.push(el('tr', {}, rowCells));
    }
    const tbody = el('tbody', {}, tbodyRows);
    const table = el('table', { className: 'sheet-table', role: 'grid' }, [thead, tbody]);
    const hoverLabel = el('div', { id: 'hover-label', className: 'hover-label', hidden: '' });

    table.addEventListener('mouseover', (e) => {
      const td = e.target.closest('td.cell');
      if (!td) {
        hoverLabel.hidden = true;
        return;
      }
      const wrapRect = gridWrap.getBoundingClientRect();
      const tdRect = td.getBoundingClientRect();
      const x = tdRect.left - wrapRect.left + gridWrap.scrollLeft + 4;
      const above = tdRect.top - wrapRect.top > 30;
      const y = above
        ? tdRect.top - wrapRect.top + gridWrap.scrollTop - 24
        : tdRect.bottom - wrapRect.top + gridWrap.scrollTop + 2;
      hoverLabel.textContent = td.getAttribute('data-hover-text') || td.getAttribute('data-addr') || '';
      hoverLabel.style.left = `${Math.max(2, Math.round(x))}px`;
      hoverLabel.style.top = `${Math.max(2, Math.round(y))}px`;
      hoverLabel.hidden = false;
    });
    table.addEventListener('mouseleave', () => {
      hoverLabel.hidden = true;
    });
    gridWrap.onscroll = () => {
      hoverLabel.hidden = true;
    };

    gridWrap.replaceChildren(table, hoverLabel);
  }

  function applyHighlight(onPath, totalKeys) {
    for (const [key, td] of state.tdByKey.entries()) {
      if (onPath.has(key)) td.setAttribute('data-on-path', 'true');
      else td.removeAttribute('data-on-path');

      if (totalKeys.has(key)) td.setAttribute('data-is-total', 'true');
      else td.removeAttribute('data-is-total');

      td.removeAttribute('data-selected-visible');
      td.classList.toggle('is-selected', key === state.selectedKey);
    }
  }

  function renderPanelEmpty() {
    if (state.data.edges.length === 0) {
      const btn = el('button', { type: 'button', className: 'link-btn', textContent: 'El Paso example' });
      btn.addEventListener('click', backToExample);
      panelEl.replaceChildren(
        el('div', { className: 'panel-empty-notice', 'data-empty': 'no-formulas' }, [
          el('p', { className: 'panel-hint' }, [
            "This workbook has no formulas, so there's nothing to trace. Cellwise maps how formulas feed totals. Try a workbook with calculations, or the ",
            btn,
            '.',
          ]),
        ])
      );
      return;
    }
    if (!state.sheetHasLinks.has(state.activeSheet)) {
      panelEl.replaceChildren(el('p', { className: 'panel-hint', textContent: 'No formulas on this sheet' }));
      return;
    }
    const firstInteresting = state.cellMap.has(`${state.activeSheet}!L14`)
      ? 'L14'
      : (state.data.cells.find((c) => c.sheet === state.activeSheet && c.formula)?.addr || null);
    if (firstInteresting) {
      const btn = el('button', { type: 'button', className: 'link-btn', textContent: firstInteresting });
      btn.addEventListener('click', () => jumpToCell(firstInteresting));
      panelEl.replaceChildren(
        el('p', { className: 'panel-hint' }, [
          'Click a cell to see every total it feeds. Try ',
          btn,
          '.',
        ])
      );
    } else {
      panelEl.replaceChildren(el('p', { className: 'panel-hint', textContent: 'Click a cell to see every total it feeds.' }));
    }
  }

  function renderPanel(key, totals) {
    const cell = state.cellMap.get(key);
    const addr = addrOf(key);
    const lbl = cell ? labelOf(cell.row_label, cell.col_label, key) : 'Empty cell';

    const children = [
      el('div', { className: 'panel-header' }, [
        el('span', { className: 'panel-addr', textContent: addr }),
        el('span', { className: 'panel-label', textContent: lbl !== addr ? lbl : '' }),
      ]),
    ];

    if (cell) {
      const exprNodes = [];
      if (cell.formula) {
        exprNodes.push(el('div', { textContent: `=${cell.formula}` }));
        if (cell.num !== null && cell.num !== undefined) {
          exprNodes.push(el('div', { className: 'panel-val-line', textContent: `Value: ${formatCellNumber(cell)}` }));
        } else if (cell.text !== null && cell.text !== undefined) {
          exprNodes.push(el('div', { className: 'panel-val-line', textContent: `Value: ${cell.text}` }));
        } else {
          exprNodes.push(el('div', { className: 'panel-val-line', textContent: '– (value not saved in the file)' }));
        }
      } else if (cell.num !== null && cell.num !== undefined) {
        exprNodes.push(el('div', { textContent: `Value: ${formatCellNumber(cell)}` }));
      } else if (cell.text !== null && cell.text !== undefined) {
        exprNodes.push(el('div', { textContent: cell.text }));
      } else {
        exprNodes.push(el('div', { textContent: 'Empty cell' }));
      }
      children.push(el('div', { className: 'panel-expr' }, exprNodes));
    } else {
      children.push(el('div', { className: 'panel-expr' }, [el('div', { textContent: 'Empty cell' })]));
    }

    const impactSec = el('div', { className: 'panel-section' });
    if (totals.length > 0) {
      impactSec.appendChild(
        el('h3', { textContent: `Feeds ${totals.length} total${totals.length === 1 ? '' : 's'}` })
      );
      const list = el('ul', { className: 'total-list' });
      for (const t of totals) {
        const tAddr = addrOf(t.key);
        const tLbl = labelOf(t.row_label, t.col_label, t.key);
        const valText = t.value === null || t.value === undefined ? '–' : fmtNumber(t.value);
        const li = el('li', { className: 'total-item', 'data-total': tAddr }, [
          el('div', { className: 'total-top' }, [
            el('span', { textContent: tLbl !== tAddr ? `${tLbl} (${tAddr})` : tAddr }),
            el('span', { className: 'total-val', textContent: valText }),
          ]),
          el('div', { className: 'total-path', textContent: t.path.map(addrOf).join(' → ') }),
        ]);
        li.addEventListener('click', () => selectCell(t.key));
        list.appendChild(li);
      }
      impactSec.appendChild(list);
    } else if (cell && cell.formula) {
      impactSec.appendChild(el('h3', { textContent: 'Feeds 0 totals' }));
      impactSec.appendChild(el('p', { className: 'panel-note', textContent: 'This is a final total' }));
    } else {
      impactSec.appendChild(el('h3', { textContent: 'Feeds 0 totals' }));
      impactSec.appendChild(
        el('p', { className: 'panel-note', textContent: 'No formula reads this cell: changing it moves nothing' })
      );
    }
    children.push(impactSec);

    const probs = state.problemsByCell.get(key) || [];
    if (probs.length > 0) {
      const probSec = el('div', { className: 'panel-section' }, [
        el('h3', { textContent: `Problems (${probs.length})` }),
      ]);
      const pList = el('ul', { className: 'problem-list' });
      for (const p of probs) {
        const cls = KNOWN_CLASSES.has(p.kind) ? `kind-${p.kind}` : 'kind-generic';
        pList.appendChild(
          el('li', { className: 'problem-item' }, [
            el('div', { className: 'problem-head' }, [
              el('span', { className: `problem-dot ${cls}` }),
              el('span', { textContent: p.title }),
            ]),
            el('div', { className: 'problem-detail', textContent: p.detail }),
          ])
        );
      }
      probSec.appendChild(pList);
      children.push(probSec);
    }

    panelEl.replaceChildren(...children);
  }

  function selectCell(key) {
    if (!key) {
      state.selectedKey = null;
      applyHighlight(new Set(), new Set());
      renderPanelEmpty();
      return;
    }
    const targetSheet = sheetOf(key) || state.activeSheet;
    if (targetSheet !== state.activeSheet && state.sheets.includes(targetSheet)) {
      state.activeSheet = targetSheet;
      renderTabs();
      renderGrid();
    }
    state.selectedKey = key;
    let totals = [];
    if (state.cellMap.has(key)) {
      totals = exec(state.db, IMPACT_QUERY, { key });
    }
    const onPath = new Set([key]);
    const totalKeys = new Set();
    for (const t of totals) {
      totalKeys.add(t.key);
      for (const nodeKey of t.path || []) {
        onPath.add(nodeKey);
      }
    }
    applyHighlight(onPath, totalKeys);
    renderPanel(key, totals);
    const td = state.tdByKey.get(key);
    if (td) {
      td.focus({ preventScroll: true });
      revealCell(td);  // scroll the grid only: scrollIntoView also scrolled the page and hid the header
      const wrapRect = gridWrap.getBoundingClientRect();
      const tdRect = td.getBoundingClientRect();
      if (
        tdRect.width > 0 && tdRect.height > 0 &&
        tdRect.left >= wrapRect.left - 1 && tdRect.right <= wrapRect.right + 1 &&
        tdRect.top >= wrapRect.top - 1 && tdRect.bottom <= wrapRect.bottom + 1
      ) {
        td.setAttribute('data-selected-visible', 'true');
      }
    }
  }

  // Scroll the grid (never the page) so the selected cell sits inside its visible area,
  // below the sticky header row and right of the row numbers.
  function revealCell(td) {
    const wrap = gridWrap;
    const head = wrap.querySelector('thead');
    const gutter = wrap.querySelector('tbody th');
    const topPad = head ? head.offsetHeight : 0;
    const leftPad = gutter ? gutter.offsetWidth : 0;
    const left = td.offsetLeft, top = td.offsetTop;
    const edges = [...wrap.querySelectorAll('thead th:not(.corner)')].map((th) => th.offsetLeft - leftPad);
    if (left - leftPad < wrap.scrollLeft || left + td.offsetWidth > wrap.scrollLeft + wrap.clientWidth) {
      const maxScroll = Math.max(0, wrap.scrollWidth - wrap.clientWidth);
      const target = Math.min(maxScroll, Math.max(0, left - leftPad - (wrap.clientWidth - leftPad - td.offsetWidth) / 2));
      // stop on a column edge so no half-hidden column sits beside the row numbers
      wrap.scrollLeft = edges.filter((x) => x <= target).pop() ?? 0;
    }
    if (top - topPad < wrap.scrollTop || top + td.offsetHeight > wrap.scrollTop + wrap.clientHeight) {
      wrap.scrollTop = Math.max(0, top - topPad - (wrap.clientHeight - topPad - td.offsetHeight) / 2);
    }
    const visible = left - leftPad >= wrap.scrollLeft - 1 && left + td.offsetWidth <= wrap.scrollLeft + wrap.clientWidth + 1
      && top - topPad >= wrap.scrollTop - 1 && top + td.offsetHeight <= wrap.scrollTop + wrap.clientHeight + 1;
    document.body.dataset.selectedVisible = String(visible);
    document.body.dataset.gridAligned = String(edges.some((x) => Math.abs(wrap.scrollLeft - x) <= 1));
  }
  function resolveCellParam(raw) {
    if (!raw) return null;
    if (state.cellMap.has(raw)) return raw;
    const upper = raw.toUpperCase();
    const onActive = `${state.activeSheet}!${upper}`;
    if (state.cellMap.has(onActive)) return onActive;
    for (const c of state.data.cells) {
      if (c.addr.toUpperCase() === upper) return c.key;
    }
    return null;
  }

  function jumpToCell(raw) {
    const resolved = resolveCellParam(raw);
    if (resolved) selectCell(resolved);
  }

  function loadIntoView(wbData, { isExample = false, cellParam = null } = {}) {
    clearError();
    if (wbData.edges.length > MAX_BROWSER_EDGES) {
      const fname = wbData.workbook?.name || 'FILE';
      showError(
        `This workbook has ${wbData.edges.length.toLocaleString('en-US')} links, too many for the browser.`,
        `Use the command line: cellwise load ${fname} --store DIR`,
        { allowBack: true }
      );
      return;
    }

    if (state.db && typeof state.db.free === 'function') {
      state.db.free();
    }
    const db = new relate.RelateDb();
    buildGraph(db, wbData.cells, wbData.edges);

    const cellMap = new Map(wbData.cells.map((c) => [c.key, c]));
    const problemsByCell = runSmells(db, vaultSmells, cellMap);

    state.db = db;
    state.data = wbData;
    state.cellMap = cellMap;
    state.feedingKeys = new Set(wbData.edges.map((e) => e.src));
    const sheetHasLinks = new Set();
    for (const e of wbData.edges) {
      sheetHasLinks.add(sheetOf(e.src));
      sheetHasLinks.add(sheetOf(e.dst));
    }
    for (const c of wbData.cells) {
      if (c.formula) sheetHasLinks.add(c.sheet);
    }
    state.sheetHasLinks = sheetHasLinks;
    state.problemsByCell = problemsByCell;
    state.selectedKey = null;
    state.sheets = wbData.workbook?.sheets?.length
      ? wbData.workbook.sheets
      : [...new Set(wbData.cells.map((c) => c.sheet))];
    state.activeSheet = state.sheets[0] || '';

    const banner = document.getElementById('example-banner');
    const backBtn = document.getElementById('back-to-example');
    if (isExample && wbData.example) {
      document.getElementById('example-title').textContent = wbData.example.title;
      document.getElementById('example-note').textContent = wbData.example.note;
      backBtn.hidden = true;
      banner.hidden = false;
      delete document.body.dataset.source;
    } else {
      document.getElementById('example-title').textContent = wbData.workbook?.name || 'Local workbook';
      document.getElementById('example-note').textContent = '';
      backBtn.hidden = false;
      banner.hidden = false;
      document.body.dataset.source = 'file';
    }

    const cappedEl = document.getElementById('capped-note');
    const capped = wbData.capped || [];
    if (capped.length > 0) {
      cappedEl.textContent = `${capped.length} range${capped.length === 1 ? '' : 's'} over 5,000 cells weren't expanded`;
      cappedEl.hidden = false;
    } else {
      cappedEl.hidden = true;
    }

    document.getElementById('status').textContent =
      `${wbData.cells.length} cells · ${wbData.edges.length} links · graph built by Relate 1.4.0 (WebAssembly) in this tab · nothing uploaded`;

    document.getElementById('loading-box').hidden = true;
    document.getElementById('app-shell').hidden = false;

    const initialKey = resolveCellParam(cellParam);
    if (initialKey) {
      const s = sheetOf(initialKey);
      if (state.sheets.includes(s)) state.activeSheet = s;
    }

    renderTabs();
    renderGrid();
    if (initialKey) {
      selectCell(initialKey);
    } else {
      renderPanelEmpty();
    }
    document.body.dataset.pageScrollY = String(Math.round(window.scrollY));  // the page itself must not move
    document.body.dataset.ready = 'true';
  }

  async function openWorkbookFromUrl(rawUrl, cellParam = null) {
    try {
      const relUrl = validateRelativeFileUrl(rawUrl);
      const resp = await fetch(relUrl);
      if (!resp.ok) throw new Error(`HTTP ${resp.status} fetching ${relUrl}`);
      const buffer = await resp.arrayBuffer();
      const fileName = relUrl.split('/').pop() || relUrl;
      const built = await parseWorkbookBuffer(fileName, buffer);
      loadIntoView(built, { isExample: false, cellParam });
    } catch (err) {
      showError(`Couldn't read this file: ${err?.message || String(err)}`, '', { allowBack: true });
    }
  }

  async function openDroppedFile(file) {
    try {
      const buffer = await file.arrayBuffer();
      const built = await parseWorkbookBuffer(file.name, buffer);
      loadIntoView(built, { isExample: false, cellParam: null });
    } catch (err) {
      showError(`Couldn't read this file: ${err?.message || String(err)}`, '', { allowBack: true });
    }
  }

  const backToExample = () => {
    try {
      loadIntoView(exampleData, { isExample: true, cellParam: null });
    } catch (err) {
      showError("Couldn't load the graph engine", err?.message || String(err));
    }
  };
  document.getElementById('back-to-example').addEventListener('click', backToExample);
  document.getElementById('error-back').addEventListener('click', backToExample);

  const dropZone = document.getElementById('drop-zone');
  const fileInput = document.getElementById('file-input');

  fileInput.addEventListener('change', () => {
    const file = fileInput.files && fileInput.files[0];
    if (file) openDroppedFile(file);
    fileInput.value = '';
  });

  dropZone.addEventListener('dragenter', (e) => {
    e.preventDefault();
    dropZone.classList.add('is-dragover');
  });
  dropZone.addEventListener('dragover', (e) => {
    e.preventDefault();
    dropZone.classList.add('is-dragover');
  });
  dropZone.addEventListener('dragleave', (e) => {
    if (!dropZone.contains(e.relatedTarget)) {
      dropZone.classList.remove('is-dragover');
    }
  });
  dropZone.addEventListener('drop', (e) => {
    e.preventDefault();
    dropZone.classList.remove('is-dragover');
    const file = e.dataTransfer?.files && e.dataTransfer.files[0];
    if (file) openDroppedFile(file);
  });

  document.addEventListener('keydown', (e) => {
    if (!state.data) return;
    if (e.key === 'Escape') {
      selectCell(null);
      return;
    }
    if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    if (document.activeElement && ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) return;
    e.preventDefault();

    const { minRow, maxRow, minCol, maxCol } = state.bounds;
    let row = minRow;
    let col = minCol;
    if (state.selectedKey) {
      const m = /!([A-Z]+)(\d+)$/.exec(state.selectedKey);
      if (m) {
        let cNum = 0;
        for (const ch of m[1]) cNum = cNum * 26 + ch.charCodeAt(0) - 64;
        col = cNum;
        row = Number(m[2]);
      }
      if (e.key === 'ArrowUp') row = Math.max(minRow, row - 1);
      if (e.key === 'ArrowDown') row = Math.min(maxRow, row + 1);
      if (e.key === 'ArrowLeft') col = Math.max(minCol, col - 1);
      if (e.key === 'ArrowRight') col = Math.min(maxCol, col + 1);
    }
    selectCell(`${state.activeSheet}!${numToCol(col)}${row}`);
  });

  try {
    if (fileParam !== null) {
      await openWorkbookFromUrl(fileParam, initialCellParam);
    } else {
      loadIntoView(exampleData, { isExample: true, cellParam: initialCellParam || 'L14' });  // open on a live path, not empty labels
    }
  } catch (err) {
    showError("Couldn't load the graph engine", err?.message || String(err));
  }
}

main();
