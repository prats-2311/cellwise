// The workbook map: several workbooks built into one Relate graph in this tab, drawn, and open to questions.
// Graph: (:Workbook)-[:HAS]->(:Sheet)-[:HAS]->(:Cell)-[:FEEDS]->(:Cell), (:Cell)-[:IS]->(:Item) for each
// labelled line item (so two files meet where they carry the same line), and (:Decision)-[:ABOUT]->(:Cell)
// for every figure a person locks. Everything shown is read back from the graph with Cypher.
// What a person adds (their files and their locks) is mirrored into a second Relate store kept in the
// browser's private file system (OPFS) and read back on the next visit. Every line item is also embedded
// in the tab, so the Ask panel can search by meaning (vector index) and by words (full-text index).
// `?map=book:sun-devil,select:L14,lock:L20,ask:locks,cypher:<query>,search:<text>,add:<url>` scripts the
// clicks (the tests use it).

import { exec, buildGraph, runSmells, parseWorkbookBuffer, CREATE_CELLS, CREATE_EDGES } from './engine.js';
import { loadEmbedder, DIMS } from './embed.js';
import { untraced } from './parse.js';
import { preview as recalcPreview } from './recalc.js';
import { ask as askAI, askChrome, chromeModelState, listModels, structureLM, structureChrome } from './agent.js';

const RELATE_URL = new URL('vendor/relate-wasm/relate.js', import.meta.url).href;
const FOLDER = 'data/folder/';
const SVGNS = 'http://www.w3.org/2000/svg';
const DEFAULT_NOTE = 'Agreed with finance. Ask the owner before changing.';
const MAX_FLOW_NODES = 1500;
const PAGES = ['overview', 'schema', 'query', 'status'];
// Starter queries for the Schema page, one per kind of node.
const STARTERS = {
  Workbook: 'MATCH (w:Workbook)-[:HAS]->(s:Sheet)\nRETURN w.title AS file, collect(s.name) AS sheets',
  Sheet: 'MATCH (s:Sheet)-[:HAS]->(c:Cell)\nRETURN s.name AS sheet, s.book AS file, count(c) AS cells\nORDER BY cells DESC',
  Cell: 'MATCH (c:Cell)-[:FEEDS]->(t:Cell)\nWHERE NOT (t)-[:FEEDS]->()\nRETURN t.key AS total, t.row_label AS line, count(c) AS fed_by\nORDER BY fed_by DESC LIMIT 15',
  Item: 'MATCH (c:Cell)-[:IS]->(i:Item)\nRETURN i.name AS line_item, count(DISTINCT c.book) AS files, collect(c.key) AS cells\nORDER BY files DESC LIMIT 15',
  Decision: 'MATCH (d:Decision)-[:ABOUT]->(c:Cell)\nRETURN c.key AS cell, d.note AS why, d.at AS at',
};
// The Query reference drawer: Cypher as Relate runs it, on this graph.
const SYNTAX = [
  ['MATCH (c:Cell)-[:FEEDS]->(t:Cell)', 'Find cells and how they connect: c is read by the formula in t.'],
  ["WHERE c.row_label CONTAINS 'Sta.'", 'Keep the matches that meet a condition. Also STARTS WITH, =, <, IN [...].'],
  ['RETURN t.key AS total, count(c) AS inputs', 'Choose the columns; count, sum, avg, min, max group the rest.'],
  ['ORDER BY inputs DESC LIMIT 10', 'Sort, and keep the first rows.'],
  ['MATCH (c:Cell {key: $key})-[:FEEDS*1..30]->(t:Cell)', 'Follow formulas 1 to 30 steps: everything a cell moves. $key is the number selected on the map.'],
  ['WHERE NOT (t)-[:FEEDS]->()', 'Only cells nothing reads: the totals.'],
  ['MATCH p = SHORTEST 1 (a:Cell {key: $key})-[:FEEDS]->+(t:Cell)', 'The shortest chain of formulas from a cell to each total.'],
  ['MATCH (a:Cell)-[:IS]->(i:Item)<-[:IS]-(b:Cell) WHERE a.book <> b.book', 'The same line item in two files.'],
  ['MATCH (d:Decision)-[:ABOUT]->(c:Cell)', 'Numbers people locked, and why (d.note).'],
  ["MATCH (i:Item) SEARCH i IN (FULLTEXT INDEX item_text FOR 'compressor' LIMIT 10)", 'Find line items by their words.'],
  ["CALL db.index.vector.queryNodes('item_vec', 5, i.embedding) YIELD node, score", 'The five line items nearest in meaning to i.'],
  ['MATCH (n) RETURN labels(n)[0] AS kind, count(*) AS n', 'What the graph holds.'],
];

// A cell with something in it. A range like SUM(G14:G19) also makes nodes for the empty cells it covers; they aren't counted.
const FILLED = "(coalesce(c.formula, '') <> '' OR c.num IS NOT NULL OR coalesce(c.text, '') <> '')";
const Q = {
  book: 'CREATE (:Workbook {id: $id, title: $title, file: $file, saved: $saved, added: $added})',
  edgesInto: 'MATCH (a:Cell)-[:FEEDS]->(b:Cell) WHERE b.key IN $keys RETURN a.key AS a, b.key AS b',
  sheets: `UNWIND $rows AS r MATCH (w:Workbook {id: $id})
CREATE (w)-[:HAS]->(:Sheet {key: r.key, name: r.name, book: $id, idx: r.idx})`,
  cellsOf: `UNWIND $rows AS r MATCH (s:Sheet {key: r.sheet}), (c:Cell {key: r.key})
SET c.book = $id, c.file = $title, c.sheet_name = s.name
CREATE (s)-[:HAS]->(c)`,
  items: `UNWIND $rows AS r MERGE (i:Item {name: r.item})
WITH i, r MATCH (c:Cell {key: r.key}) CREATE (c)-[:IS]->(i)`,
  schemaNodes: 'MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY n DESC',
  schemaRels: 'MATCH (a)-[r]->(b) RETURN labels(a)[0] AS from, type(r) AS rel, labels(b)[0] AS to, count(*) AS n ORDER BY n DESC',
  pairs: `MATCH (a:Cell)-[:IS]->(i:Item)<-[:IS]-(b:Cell)
WHERE a.book < b.book
RETURN a.book AS a, b.book AS b, count(DISTINCT i) AS shared ORDER BY shared DESC`,
  pair: `MATCH (a:Cell {book: $a})-[:IS]->(i:Item)<-[:IS]-(b:Cell {book: $b})
RETURN i.name AS line_item, a.key AS cell_a, coalesce(toString(a.num), a.text) AS value_a,
       b.key AS cell_b, coalesce(toString(b.num), b.text) AS value_b
ORDER BY line_item`,
  flow: `MATCH (a:Cell {book: $id})-[:FEEDS]->(b:Cell)
RETURN a.key AS src, b.key AS dst`,
  cellInfo: `MATCH (c:Cell) WHERE c.key IN $keys
RETURN c.key AS key, c.addr AS addr, c.sheet_name AS sheet, c.row_label AS row, c.col_label AS col,
       c.formula AS formula, c.num AS num, c.text AS text`,
  down: `MATCH (c:Cell {key: $key})-[:FEEDS*1..30]->(t:Cell)
RETURN DISTINCT t.key AS key, NOT (t)-[:FEEDS]->() AS total`,
  up: `MATCH (c:Cell {key: $key})<-[:FEEDS*1..30]-(s:Cell)
RETURN DISTINCT s.key AS key, NOT ()-[:FEEDS]->(s) AS input`,
  decide: `MATCH (c:Cell {key: $key})
CREATE (:Decision {cell: $key, verdict: 'intentional', note: $note, by: 'you', at: $at})-[:ABOUT]->(c)`,
  saveDecision: `CREATE (d:Decision {cell: $key, verdict: 'intentional', note: $note, by: 'you', at: $at})
WITH d OPTIONAL MATCH (c:Cell {key: $key})
FOREACH (_ IN CASE WHEN c IS NULL THEN [] ELSE [1] END | CREATE (d)-[:ABOUT]->(c))`,
  savedBooks: 'MATCH (w:Workbook) RETURN w.id AS id, w.title AS title, w.file AS file, w.saved AS saved, w.added AS added ORDER BY w.id',
  savedSheets: 'MATCH (s:Sheet {book: $id}) RETURN s.name AS name ORDER BY s.idx',
  savedCells: `MATCH (c:Cell {book: $id})
RETURN c.key AS key, c.sheet AS sheet, c.addr AS addr, c.row AS row, c.col AS col, c.formula AS formula,
       c.num AS num, c.text AS text, c.lits AS lits, c.row_label AS row_label, c.col_label AS col_label,
       c.sig AS sig, c.msig AS msig`,
  savedEdges: 'MATCH (a:Cell {book: $id})-[:FEEDS]->(b:Cell) RETURN a.key AS src, b.key AS dst',
  savedLocks: 'MATCH (d:Decision) RETURN d.cell AS key, d.note AS note, d.at AS at ORDER BY d.at',
  todoItems: 'MATCH (i:Item) WHERE i.embedding IS NULL RETURN i.name AS name',
  setVectors: `UNWIND $rows AS r MATCH (i:Item {name: r.name}) SET i.embedding = vector(r.v, ${DIMS}, FLOAT32)`,
  vecIndex: `CREATE VECTOR INDEX item_vec IF NOT EXISTS FOR (i:Item) ON (i.embedding)
OPTIONS {indexConfig: {\`vector.dimensions\`: ${DIMS}, \`vector.similarity_function\`: 'cosine'}}`,
  textIndex: 'CREATE FULLTEXT INDEX item_text IF NOT EXISTS FOR (i:Item) ON EACH [i.name]',
  byMeaning: `MATCH (i:Item) SEARCH i IN (VECTOR INDEX item_vec FOR vector($v, ${DIMS}, FLOAT32) LIMIT 12)
MATCH (c:Cell)-[:IS]->(i)
RETURN i.name AS line_item, vector.similarity.cosine(i.embedding, vector($v, ${DIMS}, FLOAT32)) AS score,
       collect(DISTINCT c.file) AS files, collect(c.key) AS cells`,
  byWords: `MATCH (i:Item) SEARCH i IN (FULLTEXT INDEX item_text FOR $text LIMIT 12)
MATCH (c:Cell)-[:IS]->(i)
RETURN i.name AS line_item, collect(DISTINCT c.file) AS files, collect(c.key) AS cells`,
  decision: 'MATCH (d:Decision)-[:ABOUT]->(c:Cell {key: $key}) RETURN d.note AS note',
  locked: 'MATCH (:Decision)-[:ABOUT]->(c:Cell) RETURN DISTINCT c.key AS key',
};

// The questions on the Ask tab. `needs` names the selection a question works from.
const QUESTIONS = [
  { id: 'versions', text: 'What changed between the two copies of the El Paso estimate?',
    why: 'Matches the copies line by line through shared Item nodes, so a moved column still lines up.',
    cypher: `MATCH (a:Cell)-[:IS]->(i:Item)<-[:IS]-(b:Cell)
WHERE a.book < b.book AND a.sheet_name = b.sheet_name
  AND (a.addr <> b.addr OR coalesce(toString(a.num), a.text) <> coalesce(toString(b.num), b.text))
RETURN i.name AS line_item, a.key AS copy_a, coalesce(toString(a.num), a.text) AS value_a,
       b.key AS copy_b, coalesce(toString(b.num), b.text) AS value_b
ORDER BY line_item` },
  { id: 'shared', text: 'Which line items show up in more than one file?',
    why: 'Each labelled line is an Item node; files meet where their cells point to the same Item.',
    cypher: `MATCH (c:Cell)-[:IS]->(i:Item)
WITH i, collect(DISTINCT c.file) AS files, collect(c.key) AS cells
WHERE size(files) > 1
RETURN i.name AS line_item, files, cells
ORDER BY size(files) DESC, line_item LIMIT 30` },
  { id: 'feeds', text: 'What feeds the selected total?', needs: 'cell',
    why: 'Walks FEEDS backwards from the cell, any number of steps.',
    cypher: `MATCH (s:Cell)-[:FEEDS*1..30]->(t:Cell {key: $key})
RETURN DISTINCT s.key AS cell, s.row_label AS line, s.col_label AS column, s.num AS value,
       NOT ()-[:FEEDS]->(s) AS is_input
ORDER BY is_input DESC, cell` },
  { id: 'moves', text: 'Which totals does the selected number move?', needs: 'cell',
    why: 'Walks FEEDS forwards to every cell that nothing else reads.',
    cypher: `MATCH (c:Cell {key: $key})-[:FEEDS*1..30]->(t:Cell)
WHERE NOT (t)-[:FEEDS]->()
RETURN DISTINCT t.key AS total, t.row_label AS line, t.num AS value` },
  { id: 'widest', text: 'Which totals rest on the most inputs?',
    why: 'Counts the distinct inputs behind every total in every file.',
    cypher: `MATCH (i:Cell)-[:FEEDS*1..30]->(t:Cell)
WHERE NOT ()-[:FEEDS]->(i) AND NOT (t)-[:FEEDS]->()
RETURN t.key AS total, t.file AS file, t.sheet_name AS sheet, t.row_label AS line, count(DISTINCT i) AS inputs
ORDER BY inputs DESC LIMIT 12` },
  { id: 'typed', text: 'Where are numbers typed into formulas?',
    why: 'The vault check behind this lives in vault/Smell/hardcoded-on-path.md.', smell: 'hardcoded_on_path' },
  { id: 'alike', text: 'Which lines in different files look like the same thing under another name?', needs: 'vectors',
    why: 'Each line item\'s nearest neighbours in the vector index, kept when they sit in different files. Pairs whose names differ only by a number (Sta. #1 and Sta. #2) are left out: those are different rows.',
    keep: (r) => bare(r.line_item) !== bare(r.reads_like), limit: 25,
    cypher: `MATCH (a:Item)<-[:IS]-(ca:Cell)
WITH a, collect(DISTINCT ca.book) AS a_files
CALL db.index.vector.queryNodes('item_vec', 4, a.embedding) YIELD node AS b, score
WITH a, a_files, b, score
WHERE b <> a AND a.name < b.name AND score > 0.9
MATCH (b)<-[:IS]-(cb:Cell)
WITH a, b, score, a_files, collect(DISTINCT cb.book) AS b_files, collect(DISTINCT cb.key) AS b_cells
WHERE any(f IN b_files WHERE NOT f IN a_files)
RETURN a.name AS line_item, b.name AS reads_like, round(score * 1000) / 1000 AS similarity, b_cells AS cells
ORDER BY similarity DESC LIMIT 200` },
  { id: 'locks', text: 'What did people lock, and what does it protect?',
    why: 'Each lock is a Decision node; FEEDS shows every total it holds steady.',
    cypher: `MATCH (d:Decision)-[:ABOUT]->(c:Cell)
OPTIONAL MATCH (c)-[:FEEDS*1..30]->(t:Cell) WHERE NOT (t)-[:FEEDS]->()
RETURN c.key AS cell, d.note AS why, collect(DISTINCT t.key) AS protects` },
];

function svg(tag, attrs = {}, children = []) {
  const n = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  for (const c of [].concat(children)) n.append(c);
  return n;
}
function el(tag, attrs = {}, children = []) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'className') n.className = v;
    else if (k === 'text') n.textContent = v;
    else n.setAttribute(k, v);
  }
  for (const c of [].concat(children)) if (c !== null && c !== undefined) n.append(c);
  return n;
}
const addrOf = (key) => key.slice(key.lastIndexOf('!') + 1);
const short = (n) => {
  if (n === null || n === undefined || Number.isNaN(n)) return '';
  const a = Math.abs(n);
  if (a >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (a >= 1e4) return `${Math.round(n / 1e3)}K`;
  return Number.isInteger(n) ? n.toLocaleString('en-US') : String(Math.round(n * 1000) / 1000);
};
const full = (n) => (typeof n === 'number' ? n.toLocaleString('en-US', { maximumFractionDigits: 4 }) : n ?? '');
const clip = (s, n) => (s && s.length > n ? `${s.slice(0, n - 1)}…` : s || '');
// The Enron estimates' shorthand, in plain words: shown when you hover a box or a line, and under a
// selected number.
const GLOSSARY = [
  [/\bSta\./, 'Sta. = station, a point along the pipeline'],
  [/Est\. Costs?/, 'Est. Costs = estimated cost, in dollars'],
  [/Int\., O\/H/, 'Int., O/H = interest and overhead'],
  [/\bIncl\./, 'Incl. = including'],
  [/\bExcl\./, 'Excl. = excluding'],
  [/MMcf\/d/i, 'MMcf/d = million cubic feet of gas a day'],
  [/Size \("\)/, 'Size (") = pipe diameter, in inches'],
  [/\bMiles\b/, 'Miles = length of pipe'],
  [/\bCS\b/, 'CS = compressor station, which pushes the gas along'],
  [/\bHp\b/i, 'Hp = horsepower of the compressors'],
  [/M\/L\b/, 'M/L = mainline, the main pipe'],
  [/Vol\. Incr\./, 'Vol. Incr. = added volume'],
  [/Total Vol\./, 'Total Vol. = total volume'],
  [/psig/i, 'psig = pressure, in pounds per square inch'],
  [/\bMods\b/, 'Mods = changes to existing equipment'],
  [/Not Included/, 'Not Included = costs kept outside the estimate\'s total'],
  [/Cost Range/, 'Cost Range = the low and high ends of the estimate'],
  [/Measurement Facility/, 'Measurement Facility = a meter station that measures the gas'],
  [/\bTW\b/, 'TW = Transwestern, the pipeline company'],
  [/Bloomfield|\bBLFD\b/i, 'Bloomfield = a gas hub in New Mexico'],
  [/San Juan|\bSJ\b/, 'San Juan = the gas basin the pipeline starts in'],
  [/Sub Total/i, 'Sub Total = a total before interest and overhead'],
];
const explain = (text) => (text ? GLOSSARY.filter(([re]) => re.test(text)).map(([, words]) => words).join(' · ') : '');
const bare = (name) => name.replace(/[\d.,#()\s-]+/g, ' ').trim().toLowerCase();  // a name without its numbers
const itemName = (c) => [c.row_label, c.col_label].filter(Boolean).join(' · ').replace(/\s+/g, ' ').trim();

async function main() {
  const root = document.getElementById('map');
  if (!root) return;
  const relate = await import(RELATE_URL);
  await relate.default();
  const db = new relate.RelateDb();
  const run = (q, p) => exec(db, q, p);

  const ui = {
    files: root.querySelector('.map-files'),
    canvas: root.querySelector('.map-canvas'),
    crumb: root.querySelector('.map-crumb'),
    schema: root.querySelector('.map-schema'),
    side: root.querySelector('.map-side'),
    cellPane: root.querySelector('[data-pane="cell"]'),
    askPane: root.querySelector('[data-pane="ask"]'),
    status: document.querySelector('.map-status'),
    summary: root.querySelector('.map-summary'),
    schemaCanvas: root.querySelector('.schema-canvas'),
    schemaDetail: root.querySelector('.schema-detail'),
    queryMain: root.querySelector('.query-main'),
    queryRef: root.querySelector('.query-ref'),
    statusPage: root.querySelector('.status-page'),
  };
  const initialScript = new URLSearchParams(location.search).get('map');  // read before any view writes the URL
  const state = { tab: PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'overview', answer: null, restoring: true, books: [], active: null, selected: null, smells: [], problems: new Map(), cellMap: new Map(), lit: new Set(), view: 'graph', sheetName: null, untraced: new Map(), trial: null };

  // ---- the address bar: every view is a URL, so refresh, Back and a shared link all land here ----------
  function scriptNow() {
    const parts = [];
    if (state.active) parts.push(`book:${state.active}`);
    if (state.active && state.view === 'sheet') parts.push('view:sheet');
    if (state.selected) parts.push(`select:${addrOf(state.selected)}`);
    if (state.trial) parts.push(`try:${addrOf(state.trial.key)}=${state.trial.value}`);
    if (state.answer) parts.push(state.answer);
    return parts.join(',');
  }
  function syncUrl(push) {
    if (state.restoring) return;
    const params = new URLSearchParams(location.search);
    const script = scriptNow();
    if ((params.get('map') || '') === script && location.hash === `#${state.tab}`) return;
    if (script) params.set('map', script); else params.delete('map');
    const qs = params.toString();
    history[push ? 'pushState' : 'replaceState']({ map: script }, '', `${location.pathname}${qs ? `?${qs}` : ''}#${state.tab}`);
  }

  // ---- loading ---------------------------------------------------------------------------------
  let nextId = 0;
  function addBook(wb, { id, title, short = null, persist = false, original = null, saved = null, added = null }) {
    const bid = id || `f${++nextId}`;
    const p = `${bid}::`;
    const cells = wb.cells.map((c) => ({ ...c, key: p + c.key, sheet: p + c.sheet }));
    const edges = wb.edges.map((e) => ({ src: p + e.src, dst: p + e.dst }));
    buildGraph(db, cells, edges);
    const sheets = wb.workbook?.sheets?.length ? wb.workbook.sheets : [...new Set(wb.cells.map((c) => c.sheet))];
    saved = saved || wb.workbook?.saved || null;   // when the file itself was last saved (its own properties)
    added = added || (persist ? new Date().toISOString() : null);  // when it was added here, saved automatically with it
    const statements = [
      [Q.book, { id: bid, title, file: wb.workbook?.name || title, saved, added }],
      [Q.sheets, { id: bid, rows: sheets.map((name, idx) => ({ key: p + name, name, idx })) }],
      [Q.cellsOf, { id: bid, title, rows: cells.map((c) => ({ key: c.key, sheet: c.sheet })) }],
      [Q.items, { rows: cells.filter((c) => c.row_label && (c.num !== null || (c.text && c.col_label)) && itemName(c))
        .map((c) => ({ key: c.key, item: itemName(c) })) }],
    ];
    for (const [q, params] of statements) run(q, params);
    if (persist) {  // the same graph, written to the saved store
      for (let i = 0; i < cells.length; i += 2000) store.write(CREATE_CELLS, { rows: cells.slice(i, i + 2000) });
      store.write('CREATE INDEX cell_key IF NOT EXISTS FOR (c:Cell) ON (c.key)');
      for (let i = 0; i < edges.length; i += 2000) store.write(CREATE_EDGES, { rows: edges.slice(i, i + 2000) });
      for (const [q, params] of statements) store.write(q, params);
    }
    for (const c of cells) state.cellMap.set(c.key, c);
    const sheetSet = new Set(sheets);
    let blind = 0;  // formulas whose references Cellwise can't turn into links: what they read is not in the graph
    for (const c of cells) {
      const why = c.formula ? untraced(c.formula, sheetSet) : [];
      if (why.length) { state.untraced.set(c.key, why); blind += 1; }
    }
    let fp = 2166136261;  // FNV-1a over every cell's address, formula and value: the file's content fingerprint
    for (const c of cells) for (const ch of `${c.key}|${c.formula ?? ''}|${c.num ?? ''}|${c.text ?? ''};`) { fp ^= ch.charCodeAt(0); fp = Math.imul(fp, 16777619) >>> 0; }
    state.books.push({ id: bid, fp, title, short: short || clip(title.replace(/\.(xlsx|xlsm|xls|json)$/i, '').replace(/\.cells$/, ''), 14), cells: cells.filter((c) => (c.formula ?? '') !== '' || (c.num !== null && c.num !== undefined) || String(c.text ?? '').trim() !== '').length, edges: edges.length, sheets, original, lastSaved: saved, added, blind, saved: persist || !!id?.startsWith('f') });
    nextId = Math.max(nextId, Number(/^f(\d+)$/.exec(bid)?.[1] || 0));
  }

  // ---- the saved store: Relate on OPFS, in a worker --------------------------------------------------
  const store = (() => {
    let worker = null, seq = 0, broken = null;
    const waiting = new Map();
    try {
      worker = new Worker(new URL('store-worker.js', import.meta.url), { type: 'module' });
      worker.addEventListener('message', (e) => { const w = waiting.get(e.data.id); if (w) { waiting.delete(e.data.id); w(e.data); } });
      worker.addEventListener('error', (e) => {
        broken = e.message || 'the storage worker failed';
        for (const w of waiting.values()) w({ error: broken, fatal: true });
        waiting.clear();
      });
    } catch (e) { broken = e.message; }
    const call = (q, p) => (broken ? Promise.resolve({ error: broken, fatal: true })
      : new Promise((r) => { const id = ++seq; waiting.set(id, r); worker.postMessage({ id, q, p }); }));
    return {
      async open() {
        const r = await Promise.race([call(null), new Promise((res) => setTimeout(() => res({ error: 'storage timed out', fatal: true }), 10000))]);
        if (r.error) broken = r.error;
        return !broken;
      },
      get ok() { return !broken; },
      get reason() { return broken; },
      async run(q, p) { const r = await call(q, p); if (r.error) throw new Error(r.error); return r.rows; },
      write(q, p) { if (!broken) call(q, p).then((r) => { if (r.error) console.warn('[cellwise store]', r.error); if (r.fatal) broken = r.error; }); },
    };
  })();

  async function restore() {
    if (!(await store.open())) return null;
    const books = await store.run(Q.savedBooks);
    for (const b of books) {
      const p = `${b.id}::`;
      const sheets = (await store.run(Q.savedSheets, { id: b.id })).map((r) => r.name);
      const cells = (await store.run(Q.savedCells, { id: b.id })).map((c) => ({ ...c, key: c.key.slice(p.length), sheet: c.sheet.slice(p.length) }));
      const edges = (await store.run(Q.savedEdges, { id: b.id })).map((e) => ({ src: e.src.slice(p.length), dst: e.dst.slice(p.length) }));
      addBook({ workbook: { name: b.file, sheets }, cells, edges }, { id: b.id, title: b.title, saved: b.saved, added: b.added });
    }
    const locks = await store.run(Q.savedLocks);
    for (const l of locks) {
      if (state.cellMap.has(l.key) && !run(Q.decision, { key: l.key }).length) run(Q.decide, { key: l.key, note: l.note, at: l.at });
    }
    return { files: books.length, locks: locks.length };
  }

  function renderSaved() {
    const box = root.querySelector('.map-saved');
    if (!store.ok) {
      box.replaceChildren(el('p', { text: `Not saved between visits here (${store.reason}).` }));
      root.setAttribute('data-saved', 'off');
      return;
    }
    const files = state.books.filter((b) => b.saved).length;
    const locks = run('MATCH (d:Decision) RETURN count(d) AS n')[0].n;
    root.setAttribute('data-saved', `${files} ${locks}`);
    const forget = el('button', { type: 'button', className: 'link-btn', text: 'Forget them' });
    forget.addEventListener('click', async () => { await store.run('MATCH (n) DETACH DELETE n'); location.reload(); });
    box.replaceChildren(el('p', {}, files || locks
      ? [el('b', { text: 'Saved in this browser. ' }), `${files ? `${files} added file${files > 1 ? 's' : ''}` : ''}${files && locks ? ' and ' : ''}${locks ? `${locks} lock${locks > 1 ? 's' : ''}` : ''}, kept by Relate in this browser's private storage, not on any server. `, forget]
      : [el('b', { text: 'Saved in this browser. ' }), 'Files you add and numbers you lock are kept by Relate in this browser\'s private storage, not on any server.']));
  }

  // ---- search by meaning: line items embedded in this tab ----------------------------------------------
  const EMBED_MODEL = 'all-MiniLM-L6-v2';
  function buildIndexes() {
    for (const ix of ['item_vec', 'item_text']) { try { run(`DROP INDEX ${ix} IF EXISTS`); } catch { /* first time */ } }
    run(Q.vecIndex);
    run(Q.textIndex);
  }
  // vectors saved on an earlier visit: no model needed to put them back
  async function restoreVectors() {
    const todo = run(Q.todoItems);
    if (!todo.length || !store.ok) return 0;
    let rows = [];
    try { rows = await store.run('MATCH (e:Embedding {model: $m}) WHERE e.name IN $names RETURN e.name AS name, e.v AS v', { m: EMBED_MODEL, names: todo.map((r) => r.name) }); } catch { rows = []; }
    rows = rows.filter((r) => Array.isArray(r.v) && r.v.length === DIMS);
    if (rows.length) { run(Q.setVectors, { rows }); buildIndexes(); }
    state.vectorsRestored = (state.vectorsRestored || 0) + rows.length;
    root.setAttribute('data-vectors-restored', String(state.vectorsRestored));
    return rows.length;
  }
  async function embedItems() {
    const todo = run(Q.todoItems);
    if (!todo.length || !state.embed) return;
    const vectors = await state.embed(todo.map((r) => r.name));
    const rows = todo.map((r, i) => ({ name: r.name, v: vectors[i] }));
    run(Q.setVectors, { rows });
    buildIndexes();
    if (store.ok) {  // keep them for the next visit; finished before search is called ready
      for (let i = 0; i < rows.length; i += 100) {
        try { await store.run('UNWIND $rows AS r MERGE (e:Embedding {name: r.name, model: $m}) SET e.v = r.v', { m: EMBED_MODEL, rows: rows.slice(i, i + 100) }); }
        catch (e) { console.warn('[cellwise] could not keep vectors', e.message); break; }
      }
    }
    state.vectorsComputed = (state.vectorsComputed || 0) + rows.length;
  }

  async function enableSearch() {
    root.setAttribute('data-search', 'loading');
    try {
      await restoreVectors();
      state.embed = await loadEmbedder();
      await embedItems();
      root.setAttribute('data-search', 'ready');
      if (state.tab === 'status') renderStatus();
      askBox.searchInput.disabled = false;
      askBox.searchInput.placeholder = 'Search line items by meaning, e.g. total project cost';
      askBox.searchBtn.disabled = false;
    } catch (e) {
      root.setAttribute('data-search', 'off');
      askBox.searchInput.placeholder = `Search by meaning is off here (${e.message})`;
    }
  }

  async function search(text) {
    if (!state.embed || !text.trim()) return;
    tab('ask');
    state.answer = `search:${text.trim()}`;
    syncUrl(false);
    const rows = await searchRows(text);
    askBox.list.querySelectorAll('.question').forEach((b) => b.removeAttribute('aria-pressed'));
    askBox.editor.value = `// by meaning ($v is your words, embedded in this tab)\n${Q.byMeaning}\n\n// by words\n${Q.byWords}`;
    showAnswer({ text: `Search: “${text.trim()}”`, why: `Hybrid search: the vector index finds lines that mean "${text}", the full-text index finds lines that use its words, and both lists are fused. Each hit is followed through the graph to its cells.` }, rows);
    root.setAttribute('data-searched', text);
  }

  async function searchRows(text) {
    const [v] = await state.embed([text]);
    const words = text.replace(/[^\p{L}\p{N}\s]/gu, ' ').trim();
    const meaning = run(Q.byMeaning, { v }).filter((r) => r.score >= 0.65);
    let byWords = [];
    try { byWords = words ? run(Q.byWords, { text: words }) : []; } catch { /* no keyword hits */ }
    const fused = new Map();  // reciprocal rank fusion of the two lists
    meaning.forEach((r, i) => fused.set(r.line_item, { ...r, rank: 1 / (60 + i), by: 'meaning' }));
    byWords.forEach((r, i) => {
      const hit = fused.get(r.line_item);
      if (hit) { hit.rank += 1 / (60 + i); hit.by = 'meaning + words'; } else fused.set(r.line_item, { ...r, score: null, rank: 1 / (60 + i), by: 'words' });
    });
    const order = { 'meaning + words': 0, meaning: 1, words: 2 };
    const rows = [...fused.values()].sort((a, b) => order[a.by] - order[b.by] || (b.score ?? 0) - (a.score ?? 0) || b.rank - a.rank).slice(0, 12)
      .map((r) => ({ line_item: r.line_item, found_by: r.by, similarity: r.score === null ? '' : Math.round((2 * r.score - 1) * 100) / 100, cells: r.cells }));
    return rows;
  }

  // ---- the local AI: a model in LM Studio, using tools that run on this graph ---------------------------
  const WRITES = /\b(CREATE|MERGE|SET|DELETE|DETACH|REMOVE|DROP|LOAD|FOREACH)\b/i;
  const noVectors = (v) => (Array.isArray(v) ? (v.length > 64 && v.every((x) => typeof x === 'number') ? `[vector of ${v.length}]` : v.map(noVectors))
    : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).filter(([k]) => k !== 'embedding').map(([k, x]) => [k, noVectors(x)])) : v);
  // a cell the model names loosely ("Sun Devil L46", "L46" with a file) resolved to its key
  const resolveCell = (cell, file) => {
    if (!cell) return null;
    if (state.cellMap.has(cell)) return cell;
    const addr = String(cell).split(/[\s!:]+/).pop().toUpperCase();
    const hint = `${file || ''} ${cell}`.toLowerCase();
    const books = state.books.filter((b) => [b.id, b.title, b.short].some((x) => hint.includes(String(x).toLowerCase())));
    const pool = [...state.cellMap.keys()].filter((k) => addrOf(k) === addr && (!books.length || books.some((b) => k.startsWith(`${b.id}::`))));
    return pool[0] || null;
  };
  // a file the model names loosely: "el-paso_b", "El Paso B", "copy b", "sun devil"
  const squash = (x) => String(x || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const bookFor = (f) => {
    const q = squash(f);
    if (!q) return null;
    return state.books.find((b) => [b.id, b.title, b.short].some((x) => squash(x) === q))
      || state.books.find((b) => squash(b.title).endsWith(q) || squash(b.id).endsWith(q))
      || state.books.find((b) => [b.id, b.title, b.short].some((x) => squash(x).includes(q) || q.includes(squash(x))));
  };
  // models pass lists loosely: an array, a JSON string, or "a, b"
  const asList = (v) => {
    if (Array.isArray(v)) return v.map(String);
    if (typeof v !== 'string' || !v.trim()) return [];
    try { const j = JSON.parse(v); if (Array.isArray(j)) return j.map(String); } catch { /* not JSON */ }
    return v.split(/\s*[,;\n]\s*/).filter(Boolean);
  };
  const fileOf = (key) => state.books.find((b) => key.startsWith(`${b.id}::`))?.short || '';
  const describe = (key) => { const c = state.cellMap.get(key); return { cell: key, where: `${fileOf(key)} ${addrOf(key)}`, line: itemName(c), value: c?.num ?? c?.text ?? null, formula: c?.formula || null }; };
  const AI_TOOLS = {
    shared_line_items: {
      description: 'Line items that appear in more than one file, with each file\'s cell and value. Use for: which lines are shared, repeated across estimates, and whether their values agree.',
      parameters: { type: 'object', properties: {} },
      label: () => 'Found the line items shared across files',
      run: async () => ({ rows: run(`MATCH (c:Cell)-[:IS]->(i:Item)
WITH i, collect({file: c.file, cell: c.key, value: coalesce(toString(c.num), c.text)}) AS uses, count(DISTINCT c.book) AS files
WHERE files > 1 RETURN i.name AS line_item, files, uses ORDER BY files DESC, line_item LIMIT 30`) }),
    },
    compare_files: {
      get description() { return `What changed between two particular files, line by line. Use for: compare A with B, what differs between two copies. Files: ${state.books.map((b) => `${b.id} (${b.title})`).join(', ')}`; },
      parameters: { type: 'object', properties: { file_a: { type: 'string' }, file_b: { type: 'string' } }, required: ['file_a', 'file_b'] },
      label: (a) => `Compared ${a.file_a} with ${a.file_b}`,
      run: async ({ file_a, file_b }) => {
        const pick = (f) => bookFor(f);
        const a = pick(file_a), b = pick(file_b);
        if (!a || !b) return { error: `unknown file; use one of ${state.books.map((x) => x.id).join(', ')}` };
        const rows = run(Q.pair, { a: a.id, b: b.id });
        const totals = (key) => run(Q.down, { key }).filter((r) => r.total).map((r) => `${fileOf(r.key)} ${addrOf(r.key)}`);
        const changes = rows.filter((r) => r.value_a !== r.value_b || addrOf(r.cell_a) !== addrOf(r.cell_b)).map((r) => ({
          line_item: r.line_item,
          change: [addrOf(r.cell_a) !== addrOf(r.cell_b) ? `moved from ${addrOf(r.cell_a)} to ${addrOf(r.cell_b)}` : '',
            r.value_a !== r.value_b ? `value changed from ${r.value_a} to ${r.value_b}` : 'same value'].filter(Boolean).join('; '),
          cell_a: r.cell_a, cell_b: r.cell_b,
          totals_it_feeds_in_a: totals(r.cell_a), totals_it_feeds_in_b: totals(r.cell_b),
        }));
        return { file_a: a.title, file_b: b.title, last_saved_a: a.lastSaved, last_saved_b: b.lastSaved,
          which_is_newer: newerNote([a.id, b.id]), changes, lines_in_both: rows.length,
          note: 'Each change is separate. A text cell (no number) feeds no total. Only say a change touches a total if totals_it_feeds lists it.' };
      },
    },
    what_feeds: {
      description: 'Every cell feeding a cell, any number of steps back. Use for: what feeds this total, where does this number come from.',
      parameters: { type: 'object', properties: { cell: { type: 'string' }, file: { type: 'string' } }, required: ['cell'] },
      label: (a) => `Traced what feeds ${a.cell}`,
      run: async ({ cell, file }) => {
        const key = resolveCell(cell, file);
        if (!key) return { error: 'no such cell; pass a cell key, or an address with a file' };
        const up = run(Q.up, { key });
        return { cell: describe(key), inputs: up.filter((r) => r.input).map((r) => describe(r.key)).slice(0, 30), formulas: up.filter((r) => !r.input).length, ...(coverageWarning(key) ? { warning: coverageWarning(key) } : {}) };
      },
    },
    what_it_moves: {
      description: 'Every total a cell moves, any number of steps forward. Use for: what does this number affect, which totals change if it changes.',
      parameters: { type: 'object', properties: { cell: { type: 'string' }, file: { type: 'string' } }, required: ['cell'] },
      label: (a) => `Traced what ${a.cell} moves`,
      run: async ({ cell, file }) => {
        const key = resolveCell(cell, file);
        if (!key) return { error: 'no such cell; pass a cell key, or an address with a file' };
        return { cell: describe(key), totals: run(Q.down, { key }).filter((r) => r.total).map((r) => describe(r.key)), ...(coverageWarning(key) ? { warning: coverageWarning(key) } : {}) };
      },
    },
    biggest_totals: {
      description: 'The totals across all files with their values and how many inputs each rests on. Use for: biggest totals, most complex totals.',
      parameters: { type: 'object', properties: {} },
      label: () => 'Ranked the totals by how many inputs they rest on',
      run: async () => ({ rows: run(QUESTIONS.find((q) => q.id === 'widest').cypher).map((r) => ({ ...describe(r.total), inputs: r.inputs })) }),
    },
    get_schema: {
      description: 'The kinds of node, how they link, each kind\'s properties, and the files loaded.',
      parameters: { type: 'object', properties: {} },
      label: () => 'Read the graph\'s schema',
      run: async () => ({
        nodes: run(Q.schemaNodes), relationships: run(Q.schemaRels),
        properties: Object.fromEntries(run(Q.schemaNodes).map((r) => [r.label, (run(`MATCH (n:${r.label}) RETURN keys(n) AS k LIMIT 1`)[0]?.k || []).filter((k) => k !== 'embedding')])),
        files: state.books.map((b) => ({ id: b.id, title: b.title, sheets: b.sheets })),
      }),
    },
    read_cypher: {
      description: 'Run one read-only Cypher query on the graph and get up to 40 rows. No writes.',
      parameters: { type: 'object', properties: { query: { type: 'string' } }, required: ['query'] },
      label: (a) => `Queried the graph: ${a.query || ''}`,
      run: async ({ query }) => {
        if (!query || WRITES.test(query)) return { error: 'Only read queries are allowed.' };
        const rows = run(query, state.selected ? { key: state.selected } : null);
        return { rows: noVectors(rows.slice(0, 40)), total: rows.length,
          ...(rows.length ? {} : { hint: 'No rows. Check directions: (:Cell)-[:IS]->(:Item), (:Cell)-[:FEEDS]->(:Cell), (:Sheet)-[:HAS]->(:Cell). Or use a specific tool.' }) };
      },
    },
    search_line_items: {
      description: 'Find line items by meaning and by words (vector + full-text search), with their cells.',
      parameters: { type: 'object', properties: { text: { type: 'string' } }, required: ['text'] },
      label: (a) => `Searched line items for “${a.text || ''}”`,
      run: async ({ text }) => (state.embed ? { rows: await searchRows(text || '') } : { error: 'The language model for search is still loading.' }),
    },
    show_on_map: {
      description: 'Light these cells on the map for the person. Pass cell keys.',
      parameters: { type: 'object', properties: { cells: { type: 'array', items: { type: 'string' } } }, required: ['cells'] },
      label: (a) => `Lit ${asList(a.cells).length} cell${asList(a.cells).length === 1 ? '' : 's'} on the map`,
      run: async ({ cells: raw }) => {
        const cells = asList(raw);
        const keys = [...new Set(cells.map((k) => resolveCell(k)).filter(Boolean))];
        const sig = [...keys].sort().join('|');
        if (sig && sig === ai.lastShown) return { shown: keys.length, note: 'Already on the map. Do not call show_on_map again; write your answer now.' };
        ai.lastShown = sig;
        if (keys.length) showHits(keys);
        return { shown: keys.length, unknown: cells.length - keys.length, note: 'Shown. Now write your answer.' };
      },
    },
  };
  // the same call twice gets the model nowhere: say so, so it answers
  function guarded(tools) {
    const seen = new Set();
    return Object.fromEntries(Object.entries(tools).map(([name, t]) => [name, { ...t, get description() { return t.description; }, run: async (args) => {
      const sig = `${name}:${JSON.stringify(args)}`;
      if (seen.has(sig) && name !== 'show_on_map') return { note: 'You already have this result above. Do not call it again; write your answer now.' };
      seen.add(sig);
      return t.run(args);
    } }]));
  }
  const SMALL_TOOLS = ['shared_line_items', 'compare_files', 'what_feeds', 'what_it_moves', 'biggest_totals', 'search_line_items', 'show_on_map'];
  const toolsFor = (choice) => guarded(choice === 'chrome' ? Object.fromEntries(SMALL_TOOLS.map((n) => [n, AI_TOOLS[n]])) : AI_TOOLS);
  const AI_SUGGEST = [
    'Which cost lines appear in more than one estimate, and do their values agree?',
    'What changed between the two El Paso copies, and which totals does it touch?',
    'Which total rests on the most inputs, and what are the biggest of them?',
  ];
  const ai = { panel: document.querySelector('.ai-panel'), history: [], engines: null, choice: null };
  const KIND = { read_cypher: 'Query', search_line_items: 'Search', show_on_map: 'Map', get_schema: 'Schema', shared_line_items: 'Shared',
    compare_files: 'Compare', what_feeds: 'Trace', what_it_moves: 'Trace', biggest_totals: 'Rank' };
  // the answer as plain text, for Copy: no markdown marks, cell keys written the way people read them
  const clean = (text) => text.replace(/<think>[\s\S]*?<\/think>/g, '').replace(/\*\*([^*]+)\*\*/g, '$1').replace(/`([^`]+)`/g, '$1')
    .replace(/([\w.-]+)::[^!\n]*!([A-Z]{1,3}\d+)/g, (m, id, addr) => `${state.books.find((b) => b.id === id)?.short || id} ${addr}`).trim();
  const aiContext = () => `\n\nFiles loaded (id: title): ${state.books.map((b) => `${b.id}: ${b.title}`).join('; ')}.`
    + (ai.summary ? `\n\nEarlier in this conversation:\n${ai.summary}` : '');

  function richText(text, refs = []) {  // the model's answer: paragraphs, lists, **bold** and `code`, built as DOM (never innerHTML)
    const ids = state.books.map((b) => b.id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
    const keyRe = ids ? new RegExp(`((?:${ids})::[^!\\n\`]*![A-Z]{1,3}\\d+)`) : null;
    const chip = (key) => {
      if (!state.cellMap.has(key)) return key;
      const b = el('button', { type: 'button', className: 'cell-chip', title: key }, [el('small', { text: fileOf(key) }), addrOf(key)]);
      b.addEventListener('click', () => select(key));
      return b;
    };
    // "El Paso A L32": a file's short name and an address, checked against the graph
    const esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const shorts = state.books.map((b) => b.short).filter(Boolean).sort((a, b) => b.length - a.length).map(esc).join('|');
    const refRe = shorts ? new RegExp(`((?:${shorts})\\s+[A-Z]{1,3}\\d+)(?![\\w])`) : null;
    const ref = (t) => {
      const m = /^(.*\S)\s+([A-Z]{1,3}\d+)$/.exec(t);
      const book = m && state.books.find((b) => b.short === m[1]);
      const key = book && [...state.cellMap.keys()].find((k) => k.startsWith(`${book.id}::`) && addrOf(k) === m[2]);
      if (key) { refs.push(key); return chip(key); }
      return el('span', { className: 'bad-ref', title: 'Not a cell in this file. The model may have mistyped it.', text: t });
    };
    const unquote = (text) => (refRe ? text.replace(new RegExp(`['"‘’“”]\\s*(${refRe.source})\\s*['"‘’“”]`, 'g'), '$1') : text);
    const refs2 = (raw) => { const text = unquote(raw); return (refRe ? text.split(refRe).filter(Boolean).map((t) => (refRe.test(t) && new RegExp(`^${refRe.source}$`).test(t) ? ref(t) : t)) : [text]); };
    const keys = (text) => (keyRe ? text.split(keyRe).filter(Boolean).flatMap((t) => (keyRe.test(t) && state.cellMap.has(t) ? [(refs.push(t), chip(t))] : refs2(t))) : refs2(text));
    const inline = (line) => line.split(/(\*\*[^*]+\*\*|`[^`]+`)/).filter(Boolean).flatMap((part) =>
      part.startsWith('**') ? [el('strong', {}, keys(part.slice(2, -2)))]
        : part.startsWith('`') ? (state.cellMap.has(part.slice(1, -1)) ? [chip(part.slice(1, -1))] : [el('code', { text: part.slice(1, -1) })]) : keys(part));
    const out = [];
    let list = null;
    for (const line of text.split('\n')) {
      const item = /^\s*(?:[-*]|\d+[.)])\s+(.*)$/.exec(line);
      if (item) { if (!list) { list = el(/^\s*\d/.test(line) ? 'ol' : 'ul'); out.push(list); } list.append(el('li', {}, inline(item[1]))); continue; }
      list = null;
      if (line.trim()) out.push(el('p', {}, inline(line.replace(/^#+\s*/, ''))));
    }
    return out;
  }

  // Exact figures for the answer, straight from a tool's result (never from the model's text). Most specific first:
  // a model that compares the copies and then looks at the biggest totals answered from the comparison.
  const DATA_TOOLS = ['compare_files', 'shared_line_items', 'what_feeds', 'what_it_moves', 'search_line_items', 'read_cypher', 'biggest_totals'];
  function evidence(step) {
    if (!step) return null;
    const r = step.result || {};
    const chipFor = (key) => { if (!state.cellMap.has(key)) return key; const b = el('button', { type: 'button', className: 'cell-chip' }, [el('small', { text: fileOf(key) }), addrOf(key)]); b.addEventListener('click', () => select(key)); return b; };
    const money = (v) => (v === null || v === undefined || v === '' ? '' : /^-?\d+(\.\d+)?$/.test(String(v)) ? full(Number(v)) : String(v));
    const badge = (text, kind) => el('span', { className: `tag tag-${kind}`, text });
    let head = [], rows = [], title = '';
    if (step.tool === 'compare_files' && r.changes) {
      title = `${r.changes.length} change${r.changes.length === 1 ? '' : 's'} between ${r.file_a} and ${r.file_b}`;
      head = ['Line item', 'Change', 'In A', 'In B', 'Totals it feeds'];
      rows = r.changes.map((c) => [c.line_item, badge(/moved/.test(c.change) ? (/value changed/.test(c.change) ? 'Moved + changed' : 'Moved') : 'Changed', /value changed/.test(c.change) ? 'changed' : 'moved'),
        chipFor(c.cell_a), chipFor(c.cell_b), (c.totals_it_feeds_in_a || []).join(', ') || 'none']);
    } else if (step.tool === 'shared_line_items' && r.rows) {
      title = `${r.rows.length} line items in more than one file`;
      head = ['Line item', 'Files', 'Values', ''];
      rows = r.rows.map((x) => { const vals = [...new Set(x.uses.map((u) => u.value))]; return [x.line_item, String(x.files),
        el('span', {}, x.uses.slice(0, 4).flatMap((u, i) => [i ? ' · ' : '', chipFor(u.cell), ` ${money(u.value)}`])), badge(vals.length === 1 ? 'Agrees' : 'Differs', vals.length === 1 ? 'agrees' : 'differs')]; });
    } else if ((step.tool === 'what_feeds' || step.tool === 'what_it_moves') && r.cell) {
      const list = r.inputs || r.totals || [];
      title = `${step.tool === 'what_feeds' ? 'Inputs feeding' : 'Totals moved by'} ${r.cell.where}`;
      head = ['Cell', 'Line', 'Value'];
      rows = [...list].sort((a, b) => (Math.abs(Number(b.value)) || 0) - (Math.abs(Number(a.value)) || 0)).map((x) => [chipFor(x.cell), x.line || '', money(x.value)]);
    } else if (step.tool === 'biggest_totals' && r.rows) {
      title = 'Totals, by how many inputs they rest on';
      head = ['Total', 'Line', 'Value', 'Inputs'];
      rows = r.rows.map((x) => [chipFor(x.cell), x.line || '', money(x.value), String(x.inputs)]);
    } else if (step.tool === 'search_line_items' && r.rows) {
      title = 'Line items found';
      head = ['Line item', 'Found by', 'Cells'];
      rows = r.rows.map((x) => [x.line_item, x.found_by, el('span', {}, (x.cells || []).slice(0, 4).map(chipFor))]);
    } else if (step.tool === 'read_cypher' && r.rows?.length) {
      title = `${r.total} row${r.total === 1 ? '' : 's'} from the query`;
      head = Object.keys(r.rows[0]);
      rows = r.rows.map((x) => head.map((k) => (typeof x[k] === 'string' && state.cellMap.has(x[k]) ? chipFor(x[k]) : typeof x[k] === 'object' ? JSON.stringify(x[k]) : money(x[k]))));
    }
    if (!rows.length) return null;
    const show = 8;
    const table = el('table', { className: 'ev-table' }, [el('thead', {}, el('tr', {}, head.map((h) => el('th', { text: h })))),
      el('tbody', {}, rows.map((cells, i) => el('tr', i >= show ? { hidden: '' } : {}, cells.map((c) => el('td', {}, c)))))]);
    const newer = step.tool === 'compare_files' && r.which_is_newer;  // which copy is later, from the files' own properties
    const box = el('details', { className: 'ans-evidence', open: '' }, [el('summary', {}, [el('b', { text: 'Exact figures from the graph' }), el('span', { text: ` · ${title}` })]),
      ...(newer ? [el('p', { className: 'answer-note newer-note', text: newer })] : []),
      el('div', { className: 'ev-scroll' }, table)]);
    if (rows.length > show) {
      const more = el('button', { type: 'button', className: 'ai-act', text: `Show all ${rows.length}` });
      more.addEventListener('click', () => { table.querySelectorAll('tr[hidden]').forEach((r2) => r2.removeAttribute('hidden')); more.remove(); });
      box.append(more);
    }
    return box;
  }

  const KIND_LABEL = { changed: 'Changed', moved: 'Moved', agrees: 'Agrees', differs: 'Differs', risk: 'Risk', note: 'Note' };
  function structuredAnswer(sa, refs, allowed = null) {
    const parts = [el('p', { className: 'ans-headline' }, richInline(sa.headline, refs))];
    if (sa.findings?.length) {
      parts.push(el('ul', { className: 'ans-findings' }, sa.findings.slice(0, 8).map((f) => {
        const start = refs.length;
        const top = el('div', { className: 'finding-top' }, [el('span', { className: `tag tag-${f.kind}`, text: KIND_LABEL[f.kind] || 'Note' }), el('b', {}, richInline(f.title || '', refs))]);
        const detail = f.detail ? [el('p', {}, richInline(f.detail, refs))] : [];
        const inText = new Set(refs.slice(start));  // already chips in its own sentence: not again below it
        // a finding shows only cells the answer or the tools really named
        const keep = [...new Set(asList(f.cells).map((c) => resolveAllowed(c, allowed)).filter((k) => k && !inText.has(k)))].slice(0, 8);
        keep.forEach((k) => refs.push(k));
        return el('li', { className: `finding kind-${f.kind}` }, [top, ...detail, ...(keep.length ? [el('div', { className: 'finding-cells' }, keep.map((k) => cellChip(k)))] : [])]);
      })));
    }
    if (sa.conclusion) parts.push(el('div', { className: 'ans-conclusion' }, [el('b', { text: 'Conclusion' }), el('p', {}, richInline(sa.conclusion, refs))]));
    if (sa.caveats?.length) parts.push(el('ul', { className: 'ans-caveats' }, sa.caveats.slice(0, 4).map((c) => el('li', {}, richInline(c, refs)))));
    return parts;
  }
  // a cell the model names: a full key, "El Paso A P17", or a bare "P17" that the tools returned
  const resolveAllowed = (c, allowed) => {
    const direct = resolveCell(c);
    if (direct && (!allowed || allowed.has(direct))) return direct;
    const addr = String(c).trim().toUpperCase();
    if (!/^[A-Z]{1,3}\d+$/.test(addr) || !allowed) return null;
    return [...allowed].find((k) => addrOf(k) === addr) || null;
  };
  const cellChip = (key) => { const b = el('button', { type: 'button', className: 'cell-chip', title: key }, [el('small', { text: fileOf(key) }), addrOf(key)]); b.addEventListener('click', () => select(key)); return b; };
  const richInline = (text, refs) => { const nodes = richText(String(text || ''), refs); return nodes.length === 1 && nodes[0].tagName === 'P' ? [...nodes[0].childNodes] : nodes; };
  const structuredPlain = (sa, allowed = null) => [sa.headline, ...(sa.findings || []).map((f) => {
    const cells = [...new Set(asList(f.cells).map((c) => resolveAllowed(c, allowed)).filter(Boolean))].map((k) => `${fileOf(k)} ${addrOf(k)}`);
    return `- ${KIND_LABEL[f.kind] || 'Note'}: ${f.title}${f.detail ? `. ${f.detail.replace(/\.$/, '')}` : ''}${cells.length ? ` (${cells.join(', ')})` : ''}`;
  }),
    sa.conclusion ? `Conclusion: ${sa.conclusion}` : '', ...(sa.caveats || []).map((c) => `Caveat: ${c}`)].filter(Boolean).join('\n');

  function pickModel(value) {
    const e = ai.engines.find((x) => x.value === value);
    if (!e) return;
    if (ai.choice && ai.choice !== value) { ai.chromeSession?.destroy?.(); ai.chromeSession = null; }
    ai.choice = value;
    ai.panel.querySelector('.ai-model-name').textContent = e.name;
    ai.panel.querySelectorAll('.ai-option').forEach((o) => o.setAttribute('aria-selected', String(o.dataset.value === value)));
    root.setAttribute('data-ai-model', value);
  }

  async function loadEngines() {
    if (ai.engines) return;
    const [chrome, studio] = await Promise.all([chromeModelState(), listModels().catch(() => [])]);
    const chromeOk = ['available', 'downloadable', 'downloading'].includes(chrome);
    const pretty = (id) => id.replace(/^.*\//, '').replace(/^qwen/i, 'Qwen ').replace(/-(\d+b)-?a?(\d+b)?$/i, (m, a) => ` ${a.toUpperCase()}`).replace(/-/g, ' ');
    ai.engines = [
      { value: 'chrome', group: 'In this browser', name: 'Gemma 4', meta: chrome === 'available' ? 'Built into Chrome · fast · never leaves the browser'
        : chrome === 'downloadable' || chrome === 'downloading' ? 'Built into Chrome · Chrome downloads it once' : 'Not available in this browser', ok: chromeOk },
      ...studio.map((m) => ({ value: `lmstudio:${m}`, group: 'LM Studio on this machine', name: pretty(m), meta: `${m} · more capable`, ok: true })),
    ];
    if (!studio.length) ai.engines.push({ value: '', group: 'LM Studio on this machine', name: 'Not running', meta: 'Start its local server on port 1235', ok: false });
    const menu = ai.panel.querySelector('.ai-menu');
    let group = '';
    menu.replaceChildren();
    for (const e of ai.engines) {
      if (e.group !== group) { group = e.group; menu.append(el('p', { className: 'ai-menu-group', text: group })); }
      const o = el('button', { type: 'button', className: 'ai-option', role: 'option', 'data-value': e.value, 'aria-selected': 'false', ...(e.ok ? {} : { disabled: '' }) },
        [el('span', { className: 'ai-option-name', text: e.name }), el('span', { className: 'ai-option-meta', text: e.meta })]);
      o.addEventListener('click', () => { pickModel(e.value); toggleMenu(false); });
      menu.append(o);
    }
    const usable = ai.engines.filter((e) => e.ok);
    const pick = usable.find((e) => /qwen3\.6/i.test(e.value)) || usable.find((e) => e.value.startsWith('lmstudio:')) || usable[0];
    if (pick) pickModel(pick.value); else ai.panel.querySelector('.ai-model-name').textContent = 'No local model';
    root.setAttribute('data-ai-ready', usable.length ? 'true' : 'false');
    root.setAttribute('data-ai-engines', usable.map((e) => e.value).join(' '));
  }

  function toggleMenu(open) {
    const menu = ai.panel.querySelector('.ai-menu');
    const btn = ai.panel.querySelector('.ai-model-btn');
    menu.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
  }

  async function openAI() {
    ai.panel.style.top = `${document.querySelector('.app-bar')?.offsetHeight || 0}px`;
    ai.panel.hidden = false;
    document.body.setAttribute('data-ai-open', '');
    root.setAttribute('data-ai', 'open');
    await loadEngines();
    if (!ai.engines.some((e) => e.ok)) {
      ai.panel.querySelector('.ai-empty-sub').textContent = 'No local model found. Use Chrome with its built-in AI on, or start LM Studio\'s local server with a model loaded and open this page with `cellwise web`.';
    }
    ai.panel.querySelector('.ai-input').focus();
  }

  function closeAI() {
    ai.panel.hidden = true;
    document.body.removeAttribute('data-ai-open');
    root.removeAttribute('data-ai');
  }

  // ---- the answer cache: first questions, keyed by model, question and the graph they were asked of ----
  const answers = new Map();  // when the saved store is off
  async function cacheKey(question) {
    const sig = JSON.stringify([state.books.map((b) => [b.id, b.fp, b.edges]),
      run('MATCH (d:Decision)-[:ABOUT]->(c:Cell) RETURN c.key AS k, d.note AS n ORDER BY k')]);
    const text = `${ai.choice}|${question.trim().toLowerCase().replace(/\s+/g, ' ')}|${sig}`;
    const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    return [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, '0')).join('');
  }
  async function cacheGet(key) {
    if (!store.ok) return answers.get(key) || null;
    try { const r = (await store.run('MATCH (a:Answer {key: $key}) RETURN a.payload AS payload', { key }))[0]; return r ? JSON.parse(r.payload) : null; } catch { return null; }
  }
  function cachePut(key, payload) {
    if (!store.ok) { answers.set(key, payload); return; }
    store.write('MERGE (a:Answer {key: $key}) SET a.payload = $payload, a.question = $q, a.model = $m, a.at = $at',
      { key, payload: JSON.stringify(payload), q: payload.question, m: payload.model, at: payload.at });
  }
  const ago = (iso) => {
    const s2 = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
    return s2 < 90 ? 'just now' : s2 < 5400 ? `${Math.round(s2 / 60)} minutes ago` : s2 < 129600 ? `${Math.round(s2 / 3600)} hours ago` : `${Math.round(s2 / 86400)} days ago`;
  };

  async function askLocal(question, { fresh = false } = {}) {
    if (!question.trim()) return;
    await openAI();
    if (!ai.choice) return;
    const cacheable = !ai.history.length && !ai.summary && !ai.chromeSession;
    const key = cacheable ? await cacheKey(question) : null;
    const hit = key && !fresh ? await cacheGet(key) : null;
    const log = ai.panel.querySelector('.ai-log');
    const scroll = ai.panel.querySelector('.ai-scroll');
    ai.panel.querySelector('.ai-empty').hidden = true;
    log.append(el('div', { className: 'ai-msg user' }, el('p', { text: question })));
    const steps = el('ol', { className: 'ai-steps', hidden: '' });
    const label = el('span', { className: 'ai-trace-label', text: 'Exploring the graph' });
    const trace = el('button', { type: 'button', className: 'ai-trace', 'aria-expanded': 'false' }, [el('span', { className: 'ai-dots', 'aria-hidden': 'true' }), label, el('span', { className: 'ai-trace-caret', 'aria-hidden': 'true', text: '›' })]);
    trace.addEventListener('click', () => { steps.hidden = !steps.hidden; trace.setAttribute('aria-expanded', String(!steps.hidden)); });
    const turn = el('div', { className: 'ai-msg bot', 'data-state': 'working' }, [trace, steps]);
    log.append(turn);
    scroll.scrollTop = scroll.scrollHeight;
    let n = 0;
    const lit = [];
    let lastData = null, bestData = null;
    const stepLog = [];
    ai.lastShown = '';
    const onStep = (s) => {
      n += 1;
      stepLog.push({ tool: s.tool, label: s.label, args: s.args, result: s.result });
      if (DATA_TOOLS.includes(s.tool) && !s.result?.error && Object.keys(s.result || {}).some((k) => k !== 'note')) {  // a repeat's note is not data
        lastData = s;
        if (!bestData || DATA_TOOLS.indexOf(s.tool) <= DATA_TOOLS.indexOf(bestData.tool)) bestData = s;
      }
      if (s.tool === 'show_on_map') lit.push(...asList(s.args?.cells).map((k) => resolveCell(k)).filter(Boolean));
      const meta = s.result?.error ? 'retried' : s.result?.total !== undefined ? `${s.result.total} row${s.result.total === 1 ? '' : 's'}`
        : s.result?.rows ? `${s.result.rows.length} found` : s.result?.shown !== undefined ? `${s.result.shown} lit` : '';
      const text = s.tool === 'read_cypher' ? (s.args.query || '').replace(/\s+/g, ' ') : s.label;
      steps.append(el('li', { className: `ai-step${s.result?.error ? ' failed' : ''}`, title: s.result?.error || text }, [
        el('span', { className: 'ai-step-kind', text: KIND[s.tool] || 'Step' }),
        el('span', { className: `ai-step-text${s.tool === 'read_cypher' ? ' code' : ''}`, text }),
        el('span', { className: 'ai-step-meta', text: meta })]));
      label.textContent = `Exploring the graph · ${n} step${n > 1 ? 's' : ''}`;
      scroll.scrollTop = scroll.scrollHeight;
    };
    try {
      if (hit) {  // asked before, of this same graph: show the saved answer
        hit.steps.forEach(onStep);
        if (lit.length) showHits([...new Set(lit)]);
        ai.summary = `Q: ${question}\nA: ${hit.answer}`;  // so a follow-up still has the context
        turn.setAttribute('data-cached', hit.at);
      }
      const tools = toolsFor(ai.choice);
      const { answer, messages, session, stopped } = hit ? { answer: hit.answer } : ai.choice === 'chrome'
        ? await askChrome({ question, tools, context: aiContext(), session: ai.chromeSession, onStep, onProgress: (p) => { label.textContent = `Chrome is getting its model ready · ${Math.round(p * 100)}%`; } })
        : await askAI({ question, model: ai.choice.replace(/^lmstudio:/, ''), tools, history: ai.history, context: aiContext(), onStep });
      if (messages) ai.history = messages.slice(-24);
      if (session) ai.chromeSession = session;
      if (stopped) {  // it ran out of steps: say so plainly, no dressed-up conclusion
        label.textContent = n ? `Explored the graph · ${n} step${n > 1 ? 's' : ''}` : 'No steps';
        const name = ai.engines.find((e) => e.value === ai.choice)?.name || 'The model';
        const better = ai.engines.find((e) => e.ok && e.value.startsWith('lmstudio:') && e.value !== ai.choice);
        const box = el('div', { className: 'ai-stopped' }, [el('b', { text: `${name} couldn't finish this one.` }),
          el('p', { text: 'It ran out of steps before reaching an answer. The figures it did find are below.' })]);
        if (better) {
          const b = el('button', { type: 'button', className: 'btn', text: `Ask ${better.name} instead` });
          b.addEventListener('click', () => { pickModel(better.value); askLocal(question); });
          box.append(b);
        }
        turn.append(box);
        const ev0 = evidence(bestData);
        if (ev0) turn.append(ev0);
        turn.setAttribute('data-state', 'stopped');
        scroll.scrollTop = scroll.scrollHeight;
        return;
      }
      label.textContent = 'Organising the answer';
      let sa = hit ? hit.sa : null;
      if (!hit) {
        try {
          sa = ai.choice === 'chrome' ? await structureChrome({ question, answer: clean(answer || '') })
            : await structureLM({ model: ai.choice.replace(/^lmstudio:/, ''), question, answer: clean(answer || '') });
        } catch { sa = null; }
        if (key) cachePut(key, { question, model: ai.choice, at: new Date().toISOString(), answer, sa, steps: stepLog.map((x) => ({ ...x, result: JSON.parse(JSON.stringify(x.result ?? null)) })) });
      }
      label.textContent = hit ? `Saved answer · from ${ago(hit.at)} · ${n} step${n === 1 ? '' : 's'}`
        : n ? `Explored the graph · ${n} step${n > 1 ? 's' : ''}` : 'Answered without exploring';
      const refs = [];
      const named = [];
      richText(answer || '', named);  // the cells the model's own answer names
      const fromTools = JSON.stringify([bestData?.result, lastData?.result]).match(/[\w.-]+::[^"!]*![A-Z]{1,3}\d+/g) || [];
      const allowed = new Set([...named, ...lit, ...fromTools.filter((k) => state.cellMap.has(k))]);
      turn.append(el('div', { className: `ai-answer${sa ? ' structured' : ''}` }, sa ? structuredAnswer(sa, refs, allowed) : richText(answer || '(no answer)', refs)));
      const ev = evidence(bestData);
      if (ev) turn.append(ev);
      if (!lit.length && refs.length) { lit.push(...refs); showHits([...new Set(refs)]); }  // it named cells but didn't light them
      const uniq = [...new Set(lit)];
      if (uniq.length) {
        turn.append(el('div', { className: 'ai-cells' }, [el('span', { text: 'On the map:' }), ...uniq.slice(0, 12).map((k) => {
          const b = el('button', { type: 'button', className: 'cell-chip' }, [el('small', { text: fileOf(k) }), addrOf(k)]);
          b.addEventListener('click', () => select(k));
          return b;
        })]));
      }
      const plain = sa ? clean(structuredPlain(sa, allowed)) : clean(answer || '');
      if (sa?.next_questions?.length) {
        turn.append(el('div', { className: 'ans-next' }, sa.next_questions.slice(0, 3).map((q) => {
          const b = el('button', { type: 'button', className: 'ai-card small', text: q });
          b.addEventListener('click', () => askLocal(q));
          return b;
        })));
      }
      const copy = el('button', { type: 'button', className: 'ai-act ai-copy', title: 'Copy the answer', text: 'Copy' });
      copy.addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(plain); copy.textContent = 'Copied'; } catch { copy.textContent = 'Copy failed'; }
        setTimeout(() => { copy.textContent = 'Copy'; }, 1800);
      });
      const again = el('button', { type: 'button', className: 'ai-act', title: 'Run the question again, fresh', text: hit ? 'Ask fresh' : 'Ask again' });
      again.addEventListener('click', () => { if (hit) newChatKeepLog(); askLocal(question, { fresh: true }); });
      turn.append(el('div', { className: 'ai-acts' }, [copy, again]));
      turn.setAttribute('data-state', 'done');
      turn.setAttribute('data-engine', ai.choice === 'chrome' ? 'chrome' : 'lmstudio');
    } catch (e) {
      label.textContent = 'Stopped';
      turn.append(el('p', { className: 'error', text: `The local model stopped: ${e.message}` }));
      turn.setAttribute('data-state', 'failed');
    }
    scroll.scrollTop = scroll.scrollHeight;
    root.setAttribute('data-ai-turns', String(log.querySelectorAll('.ai-msg.bot[data-state="done"]').length));
  }

  // slash commands in the composer, like a chat app's: typing "/" lists them
  const SLASH = [
    { cmd: '/new', hint: 'Start a new conversation', run: () => newChat() },
    { cmd: '/explain', hint: 'Explain the number selected on the map', run: () => (state.selected
      ? askLocal(`Explain ${fileOf(state.selected)} ${addrOf(state.selected)} (${state.selected}): what it is, what feeds it, and which totals it moves.`)
      : sayLocal('Click a number on the map first, then use /explain.')) },
    { cmd: '/compare', hint: 'What changed between two files', run: (rest) => askLocal(rest ? `Compare ${rest}: what changed, and which totals does each change touch?` : 'Compare the two El Paso copies: what changed, and which totals does each change touch?') },
    { cmd: '/search', hint: 'Find line items by meaning, e.g. /search total project cost', run: (rest) => (rest
      ? askLocal(`Search the line items for "${rest}" and tell me which files and cells they are in.`) : sayLocal('Add what to look for, e.g. /search total project cost.')) },
    { cmd: '/compact', hint: 'Keep only the questions and answers so far, to free the model\'s memory', run: () => compactChat() },
    { cmd: '/save', hint: 'Make your own shortcut: /save /costs Which cost lines differ?', run: (rest) => saveShortcut(rest) },
    { cmd: '/forget', hint: 'Remove one of your shortcuts: /forget /costs', run: (rest) => forgetShortcut(rest) },
  ];
  ai.custom = [];
  const allCommands = () => [...SLASH, ...ai.custom.map((c) => ({ cmd: c.name, hint: c.prompt, mine: true, run: () => askLocal(c.prompt) }))];
  async function loadShortcuts() {
    if (!store.ok) return;
    try { ai.custom = await store.run('MATCH (s:Shortcut) RETURN s.name AS name, s.prompt AS prompt ORDER BY s.name'); } catch { ai.custom = []; }
  }
  function saveShortcut(rest) {
    const m = /^(\/[a-z0-9-]{2,24})\s+(.+)$/i.exec(rest.trim());
    if (!m) { sayLocal('Write it as /save /name your question, e.g. /save /costs Which cost lines differ between files?'); return; }
    const name = m[1].toLowerCase();
    if (SLASH.some((c) => c.cmd === name)) { sayLocal(`${name} is a built-in command. Pick another name.`); return; }
    ai.custom = [...ai.custom.filter((c) => c.name !== name), { name, prompt: m[2] }].sort((a, b) => a.name.localeCompare(b.name));
    store.write('MERGE (s:Shortcut {name: $name}) SET s.prompt = $prompt', { name, prompt: m[2] });
    sayLocal(`Saved ${name}. Type it any time to ask: "${m[2]}"${store.ok ? ' It is kept in this browser.' : ''}`);
  }
  function forgetShortcut(rest) {
    const name = rest.trim().toLowerCase();
    if (!ai.custom.some((c) => c.name === name)) { sayLocal(`You have no shortcut called ${name || '(none given)'}.`); return; }
    ai.custom = ai.custom.filter((c) => c.name !== name);
    store.write('MATCH (s:Shortcut {name: $name}) DELETE s', { name });
    sayLocal(`Removed ${name}.`);
  }
  function compactChat() {
    const turns = [...ai.panel.querySelectorAll('.ai-msg')].map((m) => (m.classList.contains('user') ? `Q: ${m.innerText}` : `A: ${(m.querySelector('.ans-headline, .ai-answer') || m).innerText}`)).filter((t) => t.length > 3);
    if (!turns.length) { sayLocal('Nothing to compact yet.'); return; }
    ai.summary = turns.join('\n').slice(-3000);
    ai.history = [];
    ai.chromeSession?.destroy?.();
    ai.chromeSession = null;
    sayLocal(`Compacted ${turns.length} messages. The model keeps the questions and answers, not the steps.`);
  }
  function newChatKeepLog() {  // a fresh run of a saved first question: start the model's context over
    ai.history = [];
    ai.summary = '';
    ai.chromeSession?.destroy?.();
    ai.chromeSession = null;
  }
  function newChat() {
    ai.history = [];
    ai.summary = '';
    ai.chromeSession?.destroy?.();
    ai.chromeSession = null;
    ai.panel.querySelector('.ai-log').replaceChildren();
    ai.panel.querySelector('.ai-empty').hidden = false;
  }
  function sayLocal(text) {
    ai.panel.querySelector('.ai-empty').hidden = true;
    ai.panel.querySelector('.ai-log').append(el('div', { className: 'ai-msg bot note' }, el('p', { text })));
  }
  function runSlash(text) {
    const [word, ...rest] = text.trim().split(/\s+/);
    const c = allCommands().find((x) => x.cmd === word.toLowerCase());
    if (!c) return false;
    c.run(rest.join(' '));
    return true;
  }

  function setupAI() {
    for (const b of document.querySelectorAll('#ai-open, [data-ai-open]')) b.addEventListener('click', openAI);
    ai.panel.querySelector('.ai-close').addEventListener('click', closeAI);
    ai.panel.querySelector('.ai-new').addEventListener('click', newChat);
    const input = ai.panel.querySelector('.ai-input');
    const form = ai.panel.querySelector('.ai-composer');
    const grow = () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, 160)}px`; };
    input.addEventListener('input', grow);
    const slash = el('div', { className: 'ai-slash', role: 'listbox', 'aria-label': 'Commands', hidden: '' });
    form.prepend(slash);
    let active = 0;
    const matches = () => (input.value.startsWith('/') && !/\s/.test(input.value) ? allCommands().filter((c) => c.cmd.startsWith(input.value.toLowerCase())) : []);
    const drawSlash = () => {
      const m = matches();
      slash.hidden = !m.length;
      active = Math.min(active, Math.max(0, m.length - 1));
      slash.replaceChildren(...m.map((c, i) => {
        const b = el('button', { type: 'button', className: 'ai-slash-item', role: 'option', 'aria-selected': String(i === active) },
          [el('b', {}, [c.cmd, ...(c.mine ? [el('em', { text: 'yours' })] : [])]), el('span', { text: c.hint })]);
        b.addEventListener('mousedown', (e) => { e.preventDefault(); choose(c); });
        return b;
      }));
    };
    const choose = (c) => {
      slash.hidden = true;
      if (['/search', '/compare', '/save', '/forget'].includes(c.cmd)) { input.value = `${c.cmd} `; input.focus(); return; }
      input.value = ''; grow(); c.run('');
    };
    input.addEventListener('input', () => { active = 0; drawSlash(); });
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const q = input.value; input.value = ''; grow(); slash.hidden = true;
      if (q.trim().startsWith('/') && runSlash(q)) return;
      askLocal(q);
    });
    input.addEventListener('keydown', (e) => {
      const m = slash.hidden ? [] : matches();
      if (m.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) { e.preventDefault(); active = (active + (e.key === 'ArrowDown' ? 1 : m.length - 1)) % m.length; drawSlash(); return; }
      if (m.length && (e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey) { e.preventDefault(); choose(m[active]); return; }
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); }
    });
    ai.panel.querySelector('.ai-model-btn').addEventListener('click', () => toggleMenu(ai.panel.querySelector('.ai-menu').hidden));
    document.addEventListener('click', (e) => { if (!e.target.closest('.ai-model-wrap')) toggleMenu(false); });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') toggleMenu(false); });
    ai.panel.querySelector('.ai-cards').replaceChildren(...AI_SUGGEST.map((q) => {
      const b = el('button', { type: 'button', className: 'ai-card', text: q });
      b.addEventListener('click', () => askLocal(q));
      return b;
    }));
    const qs = document.getElementById('qs-toggle');
    const card = document.getElementById('quickstart');
    qs.addEventListener('click', () => { card.hidden = !card.hidden; qs.setAttribute('aria-expanded', String(!card.hidden)); });
    for (const b of document.querySelectorAll('[data-copy]')) {
      b.addEventListener('click', async () => { try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent = 'Copied'; } catch { b.textContent = 'Select and copy'; } });
    }
  }


  function recheck() {
    state.problems = runSmells(db, state.smells, state.cellMap);
  }

  async function loadFolder() {
    const [index, vault] = await Promise.all([
      fetch(`${FOLDER}index.json`).then((r) => r.json()),
      fetch('data/el-paso.json').then((r) => r.json()),
    ]);
    state.smells = vault.smells;
    state.folder = index;
    for (const f of index.files) {
      const buf = await fetch(FOLDER + f.file).then((r) => r.arrayBuffer());
      addBook(await parseWorkbookBuffer(f.file, buf), { id: f.file.replace('.cells.json', ''), title: f.title, short: f.short, original: f.original ? FOLDER + f.original : null, saved: f.saved || null });
    }
    recheck();
  }

  async function addFiles(files) {
    ui.status.textContent = `Reading ${files.length} file${files.length > 1 ? 's' : ''} in this tab…`;
    try {
      for (const file of files) addBook(await parseWorkbookBuffer(file.name, await file.arrayBuffer()), { title: file.name, persist: store.ok });
      recheck();
      await restoreVectors();
      await embedItems();
      renderSaved();
      ui.status.textContent = `Added ${files.length} file${files.length > 1 ? 's' : ''}. Nothing left this tab.`;
      showFolder();
    } catch (e) {
      ui.status.textContent = `Couldn't read that file (${e.message}).`;
    }
  }

  // ---- the side rail: files and the live schema -------------------------------------------------
  function counts(id) {
    const keys = [...state.cellMap.keys()].filter((k) => k.startsWith(`${id}::`));
    const probs = keys.filter((k) => state.problems.has(k)).length;
    const locks = run(Q.locked).filter((r) => r.key.startsWith(`${id}::`)).length;
    return { probs, locks };
  }
  const day = (iso) => new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  const addedOn = (iso) => {  // when it was added here: in local time, "today" when it was
    const d = new Date(iso);
    return d.toDateString() === new Date().toDateString() ? 'today' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  };
  // Which of two copies is newer, by when each file was last saved: evidence for "which copy is current", not proof.
  function newerNote(ids) {
    const books = [...new Set(ids)].map((id) => state.books.find((b) => b.id === id)).filter((b) => b?.lastSaved);
    if (books.length !== 2) return null;
    const [old, neu] = [...books].sort((x, y) => x.lastSaved.localeCompare(y.lastSaved));
    if (old.lastSaved === neu.lastSaved) return `Both files were last saved at the same moment (${day(neu.lastSaved)}).`;
    const tail = (t) => t.replace(/^.*,\s*/, '');
    return `${neu.title} was saved last, on ${day(neu.lastSaved)} (${tail(old.title)}: ${day(old.lastSaved)}). By its own file properties it is the later copy.`;
  }
  function renderFiles() {
    ui.files.replaceChildren(...state.books.map((b) => {
      const c = counts(b.id);
      const btn = el('button', { type: 'button', className: 'file-row', 'data-book': b.id,
        ...(state.active === b.id ? { 'aria-current': 'true' } : {}) }, [
        el('span', { className: 'file-title', text: b.title }),
        el('span', { className: 'file-meta', text: `${b.cells.toLocaleString('en-US')} cells · ${b.edges} links` +
          (c.probs ? ` · ${c.probs} problem${c.probs > 1 ? 's' : ''}` : '') + (c.locks ? ` · ${c.locks} locked` : '') +
          (b.blind ? ` · ${b.blind} formula${b.blind > 1 ? 's' : ''} Cellwise can't trace` : '') +
          (b.lastSaved ? ` · last saved ${day(b.lastSaved)}` : '') + (b.added ? ` · added ${addedOn(b.added)}` : '') }),
      ]);
      btn.addEventListener('click', () => showFlow(b.id));
      return btn;
    }));
    root.setAttribute('data-books', String(state.books.length));
  }
  function renderSchema() {
    renderSummary();
    if (!ui.schema) return;
    const nodes = run(Q.schemaNodes);
    const rels = run(Q.schemaRels);
    ui.schema.replaceChildren(
      el('p', { className: 'schema-title', text: 'What the graph holds' }),
      el('ul', { className: 'schema-nodes' }, nodes.map((r) => el('li', {}, [el('b', { text: r.label }), ` ${r.n.toLocaleString('en-US')}`]))),
      el('ul', { className: 'schema-rels' }, rels.map((r) => el('li', {}, [
        el('span', { text: r.from }), el('code', { text: `-[:${r.rel}]->` }), el('span', { text: r.to }),
        el('em', { text: ` ${r.n.toLocaleString('en-US')}` })]))),
    );
  }

  // ---- the folder view: the files, and how many line items each pair shares ------------------------
  function showFolder() {
    state.active = null;
    state.selected = null;
    root.setAttribute('data-view', 'folder');
    root.removeAttribute('data-lit');
    ui.crumb.replaceChildren(el('span', { text: `${state.books.length} files in one graph` }),
      el('span', { className: 'crumb-hint', text: 'Open a file, or click a line between two files.' }));
    const pairs = run(Q.pairs);
    const W = 1000, H = 600, cx = W / 2, cy = H / 2, BW = 250, BH = 92;
    const n = state.books.length;
    const rx = n <= 2 ? 260 : 300, ry = n <= 2 ? 0 : 170;
    const at = new Map(state.books.map((b, i) => {
      const a = -Math.PI / 2 + (i * 2 * Math.PI) / Math.max(n, 1) + (n === 4 ? Math.PI / 4 : 0);
      return [b.id, [cx + rx * Math.cos(a), cy + ry * Math.sin(a)]];
    }));
    const maxShared = Math.max(1, ...pairs.map((p) => p.shared));
    const linkG = svg('g', { class: 'links' });
    const labelG = svg('g');
    for (const p of pairs) {
      const [x1, y1] = at.get(p.a), [x2, y2] = at.get(p.b);
      const w = 2 + 10 * Math.sqrt(p.shared / maxShared);
      const line = svg('path', { class: 'link pair-link', 'data-a': p.a, 'data-b': p.b, d: `M${x1},${y1} L${x2},${y2}`, 'stroke-width': w.toFixed(1) });
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
      const text = `${p.shared} shared line${p.shared > 1 ? 's' : ''}`;
      const tag = svg('g', { class: 'pair-tag', transform: `translate(${mx},${my})`, tabindex: '0', role: 'button',
        'aria-label': `${text} between ${p.a} and ${p.b}` }, [
        svg('rect', { x: -(text.length * 3.6 + 12), y: -14, width: text.length * 7.2 + 24, height: 28 }),
        svg('text', { 'text-anchor': 'middle', y: 5 }, text)]);
      const open = () => askPair(p.a, p.b);
      for (const t of [line, tag]) {
        t.addEventListener('click', open);
        t.addEventListener('mouseenter', () => line.classList.add('is-lit'));
        t.addEventListener('mouseleave', () => line.classList.remove('is-lit'));
      }
      tag.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
      linkG.append(line);
      labelG.append(tag);
    }
    const bookG = svg('g');
    for (const b of state.books) {
      const c = counts(b.id);
      const [x, y] = at.get(b.id);
      const words = b.title.split(' ');
      const lines = [];
      for (const w of words) {
        const last = lines[lines.length - 1];
        if (last && (last + ' ' + w).length <= 22) lines[lines.length - 1] = `${last} ${w}`;
        else lines.push(w);
      }
      const node = svg('g', { class: 'book-node', transform: `translate(${x - BW / 2},${y - BH / 2})`, 'data-book': b.id,
        tabindex: '0', role: 'button', 'aria-label': `Open ${b.title}` }, [
        svg('rect', { width: BW, height: BH }),
        ...lines.slice(0, 2).map((t, i) => svg('text', { x: 16, y: 27 + i * 19, class: 'book-title' }, t)),
        svg('text', { x: 16, y: BH - 14, class: 'book-meta' },
          `${b.cells} cells · ${b.edges} links` + (c.probs ? ` · ${c.probs} problems` : '') + (c.locks ? ` · ${c.locks} locked` : '')),
        svg('g', { class: 'hit-badge', transform: `translate(${BW - 128},-15)` }, [svg('rect', { width: 128, height: 28 }),
          svg('text', { x: 64, y: 19, 'text-anchor': 'middle' }, '')]),
      ]);
      node.addEventListener('click', () => showFlow(b.id));
      node.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); showFlow(b.id); } });
      node.addEventListener('mouseenter', () => linkG.querySelectorAll('.pair-link').forEach((l) =>
        l.classList.toggle('is-lit', l.dataset.a === b.id || l.dataset.b === b.id)));
      node.addEventListener('mouseleave', () => linkG.querySelectorAll('.pair-link').forEach((l) => l.classList.remove('is-lit')));
      bookG.append(node);
    }
    const xs = [...at.values()].map((p) => p[0]), ys = [...at.values()].map((p) => p[1]);
    const vx = Math.min(...xs) - BW / 2 - 20, vy = Math.min(...ys) - BH / 2 - 20;
    const vw = Math.max(...xs) - Math.min(...xs) + BW + 40, vh = Math.max(...ys) - Math.min(...ys) + BH + 40;
    ui.canvas.replaceChildren(svg('svg', { viewBox: `${vx} ${vy} ${vw} ${vh}`, class: 'map-svg folder-svg', role: 'img',
      'aria-label': 'The files, and the line items each pair of files shares' }, [linkG, bookG, labelG]));
    markHits(state.hits || []);
    renderFiles();
    renderSchema();
    showCell(null);
    syncUrl(true);
  }

  function askPair(a, b) {
    if (!state.books.some((x) => x.id === a) || !state.books.some((x) => x.id === b)) return;
    state.answer = `pair:${a}|${b}`;
    syncUrl(false);
    const title = (id) => state.books.find((x) => x.id === id)?.title || id;
    const cypher = Q.pair.replace('$a', `'${a}'`).replace('$b', `'${b}'`);
    tab('ask');
    askBox.list.querySelectorAll('.question').forEach((x) => x.removeAttribute('aria-pressed'));
    askBox.editor.value = cypher;
    showAnswer({ text: `Lines in both ${title(a)} and ${title(b)}`, why: `The line items ${title(a)} and ${title(b)} both carry, matched through shared Item nodes, with each file's value.` },
      run(Q.pair, { a, b }));
  }

  // ---- the flow view: one workbook, inputs on the left, totals on the right -------------------------
  function layout(keys, edges) {
    const preds = new Map(keys.map((k) => [k, []]));
    const succs = new Map(keys.map((k) => [k, []]));
    for (const e of edges) { succs.get(e.src)?.push(e.dst); preds.get(e.dst)?.push(e.src); }
    const depth = new Map();
    const indeg = new Map(keys.map((k) => [k, preds.get(k).length]));
    let queue = keys.filter((k) => indeg.get(k) === 0);
    queue.forEach((k) => depth.set(k, 0));
    while (queue.length) {
      const next = [];
      for (const k of queue) for (const s of succs.get(k)) {
        depth.set(s, Math.max(depth.get(s) ?? 0, depth.get(k) + 1));
        indeg.set(s, indeg.get(s) - 1);
        if (indeg.get(s) === 0) next.push(s);
      }
      queue = next;
    }
    const maxD = Math.max(0, ...depth.values());
    for (const k of keys) if (!depth.has(k)) depth.set(k, maxD + 1);  // a loop: park it at the end
    // totals always in the last column, so the eye ends on them
    const last = Math.max(...depth.values());
    for (const k of keys) if (!succs.get(k).length && preds.get(k).length) depth.set(k, last);
    const columns = [];
    for (const k of keys) (columns[depth.get(k)] ||= []).push(k);
    const pos = (k) => { const c = state.cellMap.get(k); return [c.sheet, c.row, c.col]; };
    for (const col of columns) col?.sort((a, b) => { const [sa, ra, ca] = pos(a), [sb, rb, cb] = pos(b); return sa < sb ? -1 : sa > sb ? 1 : ra - rb || ca - cb; });
    const order = new Map();
    const reindex = () => columns.forEach((col) => col?.forEach((k, i) => order.set(k, i)));
    reindex();
    for (let pass = 0; pass < 3; pass++) {  // pull each node toward the nodes that feed it
      columns.forEach((col, d) => {
        if (!col || d === 0) return;
        const bary = (k) => { const p = preds.get(k); return p.length ? p.reduce((s, x) => s + order.get(x), 0) / p.length : order.get(k); };
        col.sort((a, b) => bary(a) - bary(b));
      });
      reindex();
    }
    return { columns: columns.filter(Boolean), preds, succs };
  }

  function showFlow(id) {
    const book = state.books.find((b) => b.id === id);
    if (!book) return;
    state.active = id;
    state.selected = null;
    state.trial = null;
    root.setAttribute('data-view', 'flow');
    const edges = run(Q.flow, { id });
    const keys = [...new Set(edges.flatMap((e) => [e.src, e.dst]))].slice(0, MAX_FLOW_NODES);
    root.setAttribute('data-nodes', String(keys.length));
    const back = el('button', { type: 'button', className: 'crumb-back', text: `All ${state.books.length} files` });
    back.addEventListener('click', showFolder);
    ui.crumb.replaceChildren(back, el('span', { className: 'crumb-sep', text: '/' }), el('span', { text: book.title }), viewToggle(),
      ...(book.original ? [el('a', { className: 'crumb-original', href: book.original, download: '', text: 'Download the original .xls' })] : []),
      el('span', { className: 'crumb-hint', text: keys.length ? 'Inputs on the left, totals on the right. Click any number. Drag to move around.' : 'This file has no formulas linking its cells.' }));
    const { columns, succs } = layout(keys, edges);
    const NW = 190, NH = 40, CG = 64, SG = 14, RG = 8, PAD = 16;
    // A very tall column (dozens of inputs) wraps into side-by-side sub-columns, so the map's shape
    // follows the window's instead of becoming a thin strip.
    const maxRows = Math.max(10, Math.ceil(Math.sqrt(keys.length / 0.23)));
    const at = new Map();
    let x = PAD, tallest = 1;
    const placed = [];
    columns.forEach((col, d) => {
      const chunks = [];
      for (let i = 0; i < col.length; i += maxRows) chunks.push(col.slice(i, i + maxRows));
      chunks.forEach((chunk, j) => {
        placed.push([chunk, x]);
        tallest = Math.max(tallest, chunk.length);
        x += NW + (j < chunks.length - 1 ? SG : CG);
      });
    });
    const W = Math.max(x - CG + PAD, 600);
    const H = PAD * 2 + tallest * (NH + RG);
    for (const [chunk, cx] of placed) {
      const colH = chunk.length * (NH + RG);
      chunk.forEach((k, i) => at.set(k, [cx, PAD + (H - PAD * 2 - colH) / 2 + i * (NH + RG)]));
    }
    const locked = new Set(run(Q.locked).map((r) => r.key));
    const linkG = svg('g', { class: 'links' });
    for (const e of edges) {
      const a = at.get(e.src), b = at.get(e.dst);
      if (!a || !b) continue;
      const x1 = a[0] + NW, y1 = a[1] + NH / 2, x2 = b[0], y2 = b[1] + NH / 2;
      const mx = (x1 + x2) / 2;
      linkG.append(svg('path', { class: 'link', 'data-src': e.src, 'data-dst': e.dst,
        d: x2 > x1 ? `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}` : `M${x1},${y1} C${x1 + 40},${y1} ${x2 - 40},${y2} ${x2},${y2}` }));
    }
    const nodeG = svg('g');
    for (const k of keys) {
      const c = state.cellMap.get(k);
      const [x, y] = at.get(k);
      const kind = !succs.get(k).length ? 'total' : edges.some((e) => e.dst === k) ? 'formula' : 'input';
      const problem = state.problems.has(k);
      const label = clip(c.row_label || c.col_label || addrOf(k), 24);
      const g = svg('g', { class: 'node', transform: `translate(${x},${y})`, 'data-key': k, 'data-addr': addrOf(k),
        'data-kind': kind, 'data-on-path': 'false', ...(problem ? { 'data-problem': 'true' } : {}),
        ...(state.untraced.has(k) ? { 'data-untraced': 'true' } : {}),
        ...(locked.has(k) ? { 'data-locked': 'true' } : {}), tabindex: '0', role: 'button',
        'aria-label': `${addrOf(k)} ${c.row_label || ''} ${full(c.num)}` }, [
        svg('title', {}, [itemName(c) || addrOf(k), explain(itemName(c))].filter(Boolean).join('\n')),
        svg('rect', { width: NW, height: NH }),
        svg('text', { x: 10, y: 16, class: 'n-label' }, label),
        svg('text', { x: 10, y: 32, class: 'n-value' }, `${addrOf(k)}  ${short(c.num) || clip(c.text, 14)}`),
        ...(problem ? [svg('circle', { cx: NW - 10, cy: 10, r: 4, class: 'n-problem' })] : []),
        ...(locked.has(k) ? [svg('text', { x: NW - 10, y: 34, class: 'n-lock', 'text-anchor': 'end' }, 'locked')] : []),
      ]);
      g.addEventListener('click', () => select(k));
      g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(k); } });
      nodeG.append(g);
    }
    const sheetNote = book.sheets.length > 1 ? svg('text', { x: PAD, y: H - 4, class: 'caption' }, `${book.sheets.length} sheets: ${book.sheets.join(', ')}`) : null;
    state.flowSize = [W, H];
    state.flowSvg = svg('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: 'map-svg flow-svg', role: 'img',
      'aria-label': `How the numbers in ${book.title} flow into its totals` }, [linkG, nodeG, ...(sheetNote ? [sheetNote] : [])]);
    state.sheetName = book.sheets[0];
    ui.crumb.append(zoomControls());
    renderCanvas();
    renderFiles();
    renderSchema();
    showCell(null);
    syncUrl(true);
  }

  // ---- the same file as its real sheet: rows and columns, in sync with the graph ----------------------
  function viewToggle() {
    const box = el('span', { className: 'view-toggle', role: 'group', 'aria-label': 'Show the file as' });
    for (const [v, label] of [['graph', 'Graph'], ['sheet', 'Sheet']]) {
      const b = el('button', { type: 'button', 'data-view-btn': v, 'aria-pressed': String(state.view === v), text: label });
      b.addEventListener('click', () => setView(v));
      box.append(b);
    }
    return box;
  }
  function setView(v) {
    if (!['graph', 'sheet'].includes(v) || !state.active) return;
    state.view = v;
    ui.crumb.querySelectorAll('[data-view-btn]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.viewBtn === v)));
    renderCanvas();
    syncUrl(true);
  }
  function renderCanvas() {
    root.setAttribute('data-view-mode', state.view);
    const hint = ui.crumb.querySelector('.crumb-hint');
    if (hint && state.flowSvg) hint.textContent = state.view === 'sheet'
      ? 'The file as it is. Click a cell: what it moves and what feeds it light up. A red corner marks a problem.'
      : 'Inputs on the left, totals on the right. Click any number. Drag to move around.';
    if (state.view === 'sheet') {
      renderSheet();
    } else {
      ui.canvas.replaceChildren(state.flowSvg);
      zoomTo('fit');
      ui.canvas.scrollTo?.({ top: 0, left: 0 });
    }
    light([...state.lit], state.selected);
  }
  const colNum = (letters) => [...letters].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0);
  const colName = (n) => { let out = ''; for (; n > 0; n = Math.floor((n - 1) / 26)) out = String.fromCharCode(65 + ((n - 1) % 26)) + out; return out; };
  function renderSheet() {
    const book = state.books.find((b) => b.id === state.active);
    const prefix = `${book.id}::${state.sheetName}!`;
    const cells = new Map();
    let maxR = 1, maxC = 1;
    for (const [k, c] of state.cellMap) {
      if (!k.startsWith(prefix)) continue;
      const m = /^([A-Z]+)(\d+)$/.exec(addrOf(k));
      if (!m) continue;
      const r = Number(m[2]), col = colNum(m[1]);
      cells.set(`${m[1]}${r}`, [k, c]);
      maxR = Math.max(maxR, r); maxC = Math.max(maxC, col);
    }
    const locked = new Set(run(Q.locked).map((r) => r.key));
    const head = el('tr', {}, [el('th', { className: 'sheet-corner' }), ...Array.from({ length: maxC }, (_, i) => el('th', { scope: 'col', text: colName(i + 1) }))]);
    const body = [];
    for (let r = 1; r <= maxR; r++) {
      const tds = [el('th', { scope: 'row', text: String(r) })];
      for (let ci = 1; ci <= maxC; ci++) {
        const addr = `${colName(ci)}${r}`;
        const hit = cells.get(addr);
        if (!hit) { tds.push(el('td', { 'data-addr': addr })); continue; }
        const [k, c] = hit;
        const isNum = c.num !== null && c.num !== undefined;
        const td = el('td', { className: 'sheet-cell', 'data-addr': addr, 'data-key': k, 'data-on-path': 'false',
          'data-kind': c.formula ? 'formula' : isNum ? 'input' : 'text', tabindex: '0',
          ...(c.formula ? { title: `=${c.formula}` } : {}),
          ...(state.problems.has(k) ? { 'data-problem': 'true' } : {}), ...(locked.has(k) ? { 'data-locked': 'true' } : {}),
          ...(state.untraced.has(k) ? { 'data-untraced': 'true' } : {}) },
          isNum ? Number(c.num).toLocaleString('en-US', { maximumFractionDigits: 2 }) : String(c.text ?? ''));
        td.addEventListener('click', () => select(k));
        td.addEventListener('keydown', (e) => { if (e.key === 'Enter') select(k); });
        if (isNum) td.addEventListener('dblclick', () => editInPlace(td, k));
        tds.push(td);
      }
      body.push(el('tr', {}, tds));
    }
    const tabs = el('div', { className: 'sheet-tabs', role: 'tablist', 'aria-label': 'Sheets' }, book.sheets.map((name) => {
      const b = el('button', { type: 'button', className: 'sheet-tab', role: 'tab', 'aria-selected': String(name === state.sheetName), text: name });
      b.addEventListener('click', () => { state.sheetName = name; renderSheet(); light([...state.lit], state.selected); });
      return b;
    }));
    ui.canvas.replaceChildren(el('div', { className: 'sheet-view' }, [tabs,
      el('div', { className: 'sheet-scroll' }, el('table', { className: 'sheet-grid', 'aria-label': `${book.title}, ${state.sheetName}` },
        [el('thead', {}, head), el('tbody', {}, body)]))]));
    paintTrial();
  }

  function zoomTo(how) {  // the flow map: fit it to the window, or step in and out
    const s = ui.canvas.querySelector('.flow-svg');
    if (!s || !state.flowSize) return;
    const [W, H] = state.flowSize;
    const whole = Math.min(1, (ui.canvas.clientWidth - 8) / W, (ui.canvas.clientHeight - 8) / H);  // the whole map in view
    const fit = Math.max(0.55, whole);
    const factor = typeof how === 'number' ? how : how === 'in' ? 1.25 : 0.8;
    state.zoom = how === 'fit' ? fit : Math.min(2, Math.max(Math.min(whole, fit), (state.zoom || fit) * factor));
    s.setAttribute('width', String(Math.round(W * state.zoom)));
    s.setAttribute('height', String(Math.round(H * state.zoom)));
    root.setAttribute('data-zoom', state.zoom.toFixed(2));
  }
  function zoomControls() {
    const box = el('span', { className: 'zoom', role: 'group', 'aria-label': 'Zoom' });
    for (const [how, label, name] of [['out', '−', 'Zoom out'], ['fit', 'Fit', 'Fit to the window'], ['in', '+', 'Zoom in']]) {
      const b = el('button', { type: 'button', 'aria-label': name, text: label });
      b.addEventListener('click', () => zoomTo(how));
      box.append(b);
    }
    return box;
  }

  // Drag the canvas to move around it; pinch, or Ctrl/Cmd + scroll, zooms the flow map around the pointer.
  (() => {
    let drag = null, moved = false;
    ui.canvas.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || e.target.closest('button, a, input, .sheet-tab')) return;
      const p = (ui.canvas.querySelector('.sheet-scroll') || ui.canvas);
      drag = { x: e.clientX, y: e.clientY, left: p.scrollLeft, top: p.scrollTop, id: e.pointerId, p };
      moved = false;
    });
    ui.canvas.addEventListener('pointermove', (e) => {
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
      if (!moved && Math.hypot(dx, dy) < 4) return;  // a click, not a drag
      if (!moved) { moved = true; ui.canvas.setPointerCapture?.(drag.id); root.setAttribute('data-panning', ''); }
      drag.p.scrollLeft = drag.left - dx;
      drag.p.scrollTop = drag.top - dy;
    });
    const end = () => { drag = null; root.removeAttribute('data-panning'); };
    ui.canvas.addEventListener('pointerup', end);
    ui.canvas.addEventListener('pointercancel', end);
    ui.canvas.addEventListener('click', (e) => { if (moved) { e.stopPropagation(); e.preventDefault(); moved = false; } }, true);
    ui.canvas.addEventListener('wheel', (e) => {
      if (!(e.ctrlKey || e.metaKey) || !ui.canvas.querySelector('.flow-svg')) return;
      e.preventDefault();
      const box = ui.canvas.getBoundingClientRect();
      const px = e.clientX - box.left, py = e.clientY - box.top;
      const before = state.zoom || 1;
      const cx = (ui.canvas.scrollLeft + px) / before, cy = (ui.canvas.scrollTop + py) / before;
      zoomTo(Math.exp(-e.deltaY * 0.01));
      ui.canvas.scrollLeft = cx * state.zoom - px;
      ui.canvas.scrollTop = cy * state.zoom - py;
    }, { passive: false });
  })();

  function light(keys, focus = null) {
    state.lit = new Set(keys);
    ui.canvas.querySelectorAll('.node, .sheet-cell').forEach((n) => {
      n.setAttribute('data-on-path', String(state.lit.has(n.dataset.key)));
      n.toggleAttribute('data-selected', n.dataset.key === focus);
    });
    const on = new Set([...state.lit, ...(focus ? [focus] : [])]);
    ui.canvas.querySelectorAll('.links .link').forEach((l) => l.classList.toggle('is-lit', on.has(l.dataset.src) && on.has(l.dataset.dst)));
    root.toggleAttribute('data-lit', on.size > 0);
  }

  // ---- the cell pane ----------------------------------------------------------------------------
  function select(key) {
    const book = key.slice(0, key.indexOf('::'));
    if (state.active !== book) showFlow(book);
    state.selected = key;
    if (state.trial && state.trial.key !== key) { state.trial = null; paintTrial(); }
    const sheetOf = state.cellMap.get(key)?.sheet?.split('::')[1];
    if (state.view === 'sheet' && sheetOf && sheetOf !== state.sheetName) { state.sheetName = sheetOf; renderSheet(); }
    const down = run(Q.down, { key });
    const up = run(Q.up, { key });
    light([...down, ...up].map((r) => r.key), key);
    const node = ui.canvas.querySelector(`.node[data-key="${CSS.escape(key)}"], .sheet-cell[data-key="${CSS.escape(key)}"]`);
    node?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    showCell(key, { totals: down.filter((r) => r.total).map((r) => r.key), inputs: up.filter((r) => r.input).map((r) => r.key) });
    tab('cell');
    syncUrl(true);
  }

  // ---- try a value: recompute everything the cell moves, in the page, and keep nothing -------------------
  const fmtNum = (v) => (typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: 2 }) : '');
  function tryValue(key, value) {
    if (!Number.isFinite(value)) return;
    const book = state.books.find((b) => key.startsWith(`${b.id}::`));
    if (!book) return;
    if (state.active !== book.id) showFlow(book.id);
    const down = run(Q.down, { key });
    const scope = [key, ...down.map((r) => r.key)];
    const res = recalcPreview({ key, value, scope, edges: run(Q.edgesInto, { keys: scope }), cells: state.cellMap,
      sheetOf: (k) => state.cellMap.get(k).sheet.split('::')[1], keyOf: (sh, a) => `${book.id}::${sh}!${a}`, sheets: new Set(book.sheets) });
    const before = (k) => state.cellMap.get(k)?.num ?? null;
    state.trial = {
      key, value,
      cells: new Map(scope.map((k) => [k, { before: before(k), after: res.tainted.has(k) ? null : res.values.get(k) ?? null, tainted: res.tainted.has(k) }])),
      totals: down.filter((r) => r.total).map((r) => r.key),
    };
    state.selected = null;  // so select() keeps this trial and re-renders the panel with it
    select(key);
    paintTrial();
  }
  function clearTrial(key) {  // back to the file's own numbers, and out of the URL so a refresh keeps it that way
    state.trial = null; paintTrial(); state.selected = null; select(key); syncUrl(true);
  }
  function paintTrial() {  // the preview's numbers, on the grid and on the map
    ui.canvas.querySelectorAll('[data-preview]').forEach((n) => {
      n.removeAttribute('data-preview');
      if (n.dataset.was !== undefined) { n.textContent = n.dataset.was; delete n.dataset.was; }
    });
    if (!state.trial) return;
    for (const [k, v] of state.trial.cells) {
      const edited = k === state.trial.key;
      const moved = edited || v.tainted || (v.after !== null && v.before !== null && Math.abs(v.after - v.before) > 1e-9);
      if (!moved) continue;
      const mark = edited ? 'edited' : v.tainted ? 'unknown' : 'moved';
      const td = ui.canvas.querySelector(`.sheet-cell[data-key="${CSS.escape(k)}"]`);
      if (td) {
        td.dataset.was = td.textContent;
        td.textContent = v.tainted ? '?' : fmtNum(v.after);
        td.setAttribute('data-preview', mark);
        td.title = `${td.title ? `${td.title}\n` : ''}was ${fmtNum(v.before)}`;
      }
      ui.canvas.querySelector(`.node[data-key="${CSS.escape(k)}"]`)?.setAttribute('data-preview', mark);
    }
  }
  function editInPlace(td, key) {
    const input = el('input', { type: 'text', className: 'cell-edit', value: fmtNum(state.cellMap.get(key)?.num), 'aria-label': `Try a value for ${addrOf(key)}` });
    td.replaceChildren(input);
    input.focus(); input.select();
    const done = (commit) => {
      const raw = input.value.replace(/[,\s$]/g, ''), v = Number(raw);
      if (commit && !raw) clearTrial(key);  // emptied: not a try of 0
      else if (commit && Number.isFinite(v)) { tryValue(key, v); syncUrl(true); } else renderCanvas();
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') done(true); if (e.key === 'Escape') done(false); });
    input.addEventListener('blur', () => done(false), { once: true });
  }
  function trialBox(key) {
    const form = el('form', { className: 'trial-form' }, [
      el('label', { text: 'Try a different value' }),
      el('input', { type: 'text', inputmode: 'decimal', value: state.trial?.key === key ? fmtNum(state.trial.value) : '', placeholder: fmtNum(state.cellMap.get(key)?.num) || 'a number', 'aria-label': 'A value to try' }),
      el('button', { type: 'submit', className: 'btn btn-quiet', text: 'Preview' }),
    ]);
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const raw = form.querySelector('input').value.replace(/[,\s$]/g, ''), v = Number(raw);
      if (!raw) clearTrial(key);  // an empty box means "no preview"
      else if (Number.isFinite(v)) { tryValue(key, v); syncUrl(true); }
    });
    const box = el('div', { className: 'rel-block trial-block' }, [form]);
    const t = state.trial?.key === key ? state.trial : null;
    if (!t) { box.append(el('p', { className: 'pane-small', text: 'Shows every total it would move, recomputed here. Nothing is saved. In the sheet, double-click a number to do the same.' })); return box; }
    const locked = run(Q.decision, { key })[0];
    const rows = t.totals.map((k) => {
      const v = t.cells.get(k);
      const delta = v.after !== null && v.before !== null ? v.after - v.before : null;
      return el('li', {}, [el('b', { text: `${addrOf(k)} ` }), `${clip(itemName(state.cellMap.get(k)) || '', 34)} `,
        el('span', { className: 'trial-move', text: v.tainted ? `${fmtNum(v.before)} → not recomputed (a function the page can't compute)`
          : `${fmtNum(v.before)} → ${fmtNum(v.after)}${delta ? ` (${delta > 0 ? '+' : '−'}${fmtNum(Math.abs(delta))})` : ' (no change)'}` })]);
    });
    box.append(
      el('p', { className: 'trial-banner' }, [el('b', { text: 'Preview only: nothing is saved. ' }),
        locked ? `This number is locked ("${locked.note}"); an agent writing this change would be refused.` : 'An agent using Cellwise asks before it writes a change like this.']),
      t.totals.length ? el('ul', { className: 'trial-totals' }, rows)
        : el('p', { text: 'No total moves: nothing reads this cell, so a change here changes no result.' }),
      ...(coverageWarning(key) ? [el('p', { className: 'pane-small', text: coverageWarning(key) })] : []),
    );
    const clear = el('button', { type: 'button', className: 'link-btn', text: 'Clear the preview' });
    clear.addEventListener('click', () => clearTrial(key));
    box.append(clear);
    return box;
  }

  // Where the graph can't see: this cell's own formula, or any formula in its file Cellwise can't trace.
  function blindIn(key) { const id = key.slice(0, key.indexOf('::')); return state.books.find((b) => b.id === id)?.blind || 0; }
  function coverageWarning(key) {
    const n = blindIn(key);
    return n ? `${n} formula${n > 1 ? 's' : ''} in this file read${n > 1 ? '' : 's'} cells through names, INDIRECT, OFFSET or links Cellwise can't trace, so totals or inputs that go through them may be missing here.` : null;
  }
  function coverageNote(key) {
    const own = state.untraced.get(key), warn = coverageWarning(key);
    if (!own && !warn) return null;
    return el('div', { className: 'rel-block coverage-block' }, [
      el('h4', { text: 'What the graph can\'t see' }),
      ...(own ? [el('p', { text: `This formula uses ${own.join('; ')}. What it reads through those isn't in the graph.` })] : []),
      ...(warn ? [el('p', { text: warn })] : []),
    ]);
  }

  function cellLink(k) {
    const c = state.cellMap.get(k);
    const b = el('button', { type: 'button', className: 'cell-link' }, [el('b', { text: addrOf(k) }),
      ` ${clip(c?.row_label || c?.col_label || '', 30)} `, el('span', { text: short(c?.num) })]);
    b.addEventListener('click', () => select(k));
    return b;
  }

  function showCell(key, rel = {}) {
    if (!key) {
      ui.cellPane.replaceChildren(el('p', { className: 'pane-empty', text: state.active
        ? 'Click a number on the map to see what it moves and what feeds it.'
        : 'Pick a file on the map, or ask a question.' }));
      return;
    }
    const c = state.cellMap.get(key);
    const decision = run(Q.decision, { key })[0];
    const probs = state.problems.get(key) || [];
    const lockBox = el('div', { className: 'lock-box' });
    if (decision) {
      lockBox.append(el('p', { className: 'locked-note' }, [el('b', { text: 'Locked. ' }), decision.note]),
        el('p', { className: 'pane-small', text: 'An AI using Cellwise is refused if it tries to change this cell. That is what happens in the real run below.' }));
    } else {
      const input = el('input', { type: 'text', value: DEFAULT_NOTE, 'aria-label': 'Why this number is agreed' });
      const form = el('form', { className: 'lock-form' }, [el('label', { text: 'Lock this number, and say why' }), input,
        el('button', { type: 'submit', className: 'btn', text: 'Lock it' })]);
      form.addEventListener('submit', (e) => { e.preventDefault(); lock(key, input.value.trim() || DEFAULT_NOTE); });
      lockBox.append(form);
    }
    const inputLinks = (inputs) => {
      const box = el('div', { className: 'cell-links' }, inputs.slice(0, 12).map(cellLink));
      if (inputs.length <= 12) return box;
      const more = el('button', { type: 'button', className: 'link-btn', text: `Show all ${inputs.length}` });
      more.addEventListener('click', () => { box.replaceChildren(...inputs.map(cellLink)); more.remove(); });
      return el('div', {}, [box, more]);
    };
    ui.cellPane.replaceChildren(...[
      el('p', { className: 'cell-where', text: `${c.sheet_name || c.sheet.split('::')[1]} · ${addrOf(key)}` }),
      el('h3', { className: 'cell-name', text: itemName(c) || addrOf(key) }),
      explain(itemName(c)) ? el('p', { className: 'plain' }, [el('b', { text: 'In plain words: ' }), explain(itemName(c))]) : null,
      el('p', { className: 'cell-value', text: full(c.num) || c.text || '' }),
      c.formula ? el('p', {}, el('code', { text: `=${c.formula}` })) : null,
      el('div', { className: 'rel-block' }, [
        el('h4', { text: rel.totals?.length ? `Feeds ${rel.totals.length} total${rel.totals.length > 1 ? 's' : ''}` : 'Feeds no other cell' }),
        el('div', { className: 'cell-links' }, (rel.totals || []).map(cellLink)),
      ]),
      rel.inputs?.length ? el('div', { className: 'rel-block' }, [
        el('h4', { text: `Rests on ${rel.inputs.length} input${rel.inputs.length > 1 ? 's' : ''}` }),
        inputLinks(rel.inputs),
      ]) : null,
      trialBox(key),
      coverageNote(key),
      probs.length ? el('div', { className: 'rel-block problems-block' }, [el('h4', { text: 'Problems' }),
        ...probs.map((p) => el('p', {}, [el('b', { text: `${p.title}. ` }), p.detail]))]) : null,
      lockBox,
      el('details', { className: 'cypher' }, [el('summary', { text: 'The Relate queries' }),
        el('pre', {}, el('code', { text: `${Q.down}\n\n${Q.up}` }))]),
    ].filter(Boolean));  // replaceChildren would print a null as the word "null"
  }

  function lock(key, note = DEFAULT_NOTE) {
    if (!run(Q.decision, { key }).length) {
      const at = new Date().toISOString();
      run(Q.decide, { key, note, at });
      store.write(Q.saveDecision, { key, note, at });
      renderSaved();
    }
    const book = key.slice(0, key.indexOf('::'));
    showFlow(book);
    select(key);
  }

  // ---- the ask pane -----------------------------------------------------------------------------
  const askBox = { list: null, editor: null, out: null };
  function buildAsk() {
    askBox.list = el('div', { className: 'questions' }, QUESTIONS.map((q) => {
      const b = el('button', { type: 'button', className: 'question', 'data-q': q.id, text: q.text });
      b.addEventListener('click', () => ask(q.id));
      return b;
    }));
    askBox.foldLabel = el('summary', { text: 'Questions to ask the graph' });
    askBox.fold = el('details', { className: 'questions-fold', open: '' }, [askBox.foldLabel, askBox.list]);
    askBox.editor = el('textarea', { className: 'cypher-editor', rows: '6', spellcheck: 'false', 'aria-label': 'Cypher query' });
    askBox.editor.value = 'MATCH (w:Workbook)-[:HAS]->(s:Sheet)\nRETURN w.title AS file, collect(s.name) AS sheets';
    const runBtn = el('button', { type: 'button', className: 'btn', text: 'Run' });
    runBtn.addEventListener('click', () => runCypher(askBox.editor.value));
    askBox.editor.addEventListener('keydown', (e) => { if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') runCypher(askBox.editor.value); });
    askBox.out = el('div', { className: 'answer', 'aria-live': 'polite' });
    askBox.toEditor = el('button', { type: 'button', className: 'link-btn to-editor', text: 'See and edit the Cypher behind this answer' });
    askBox.toEditor.addEventListener('click', () => page('query'));
    buildQuery(runBtn);
    askBox.searchInput = el('input', { type: 'search', className: 'search-input', disabled: '', 'aria-label': 'Search line items',
      placeholder: 'Search by meaning (loading the language model in this tab…)' });
    askBox.searchBtn = el('button', { type: 'submit', className: 'btn', disabled: '', text: 'Search' });
    const form = el('form', { className: 'search-form' }, [askBox.searchInput, askBox.searchBtn]);
    form.addEventListener('submit', (e) => { e.preventDefault(); search(askBox.searchInput.value); });
    ui.askPane.replaceChildren(form, askBox.fold, askBox.out, askBox.toEditor);
  }

  function ask(id, where = 'side') {
    const q = QUESTIONS.find((x) => x.id === id);
    if (!q) return;
    const target = where === 'query' ? askBox.qOut : askBox.out;
    if (where === 'query') page('query'); else tab('ask');
    state.answer = `ask:${id}`;
    syncUrl(false);
    askBox.list.querySelectorAll('.question').forEach((b) => b.toggleAttribute('aria-pressed', b.dataset.q === id));
    if (q.needs === 'vectors' && root.getAttribute('data-search') !== 'ready') {
      target.replaceChildren(el('p', { className: 'pane-empty', text: 'The language model is still loading in this tab. Ask again in a moment.' }));
      return;
    }
    if (q.needs === 'cell' && !state.selected) {
      target.replaceChildren(el('p', { className: 'pane-empty', text: 'Click a number on the map first, then ask again.' }));
      return;
    }
    if (q.smell) {
      const smell = state.smells.find((s) => s.kind === q.smell);
      askBox.editor.value = smell.query.trim();
      showAnswer(q, [...state.problems].filter(([, ps]) => ps.some((p) => p.kind === q.smell))
        .map(([k, ps]) => ({ cell: k, problem: ps.find((p) => p.kind === q.smell).detail })), target);
      return;
    }
    askBox.editor.value = q.cypher;
    try {
      let rows = run(q.cypher, q.needs === 'cell' ? { key: state.selected } : null);
      if (q.keep) rows = rows.filter(q.keep).slice(0, q.limit);
      showAnswer(q, rows, target);
      const note = id === 'versions' && newerNote(rows.flatMap((r) => [r.copy_a, r.copy_b]).filter(Boolean).map((k) => k.slice(0, k.indexOf('::'))));
      if (note) target.prepend(el('p', { className: 'answer-note newer-note', text: note }));
    } catch (e) {
      target.replaceChildren(el('p', { className: 'error', text: e.message }));
    }
  }

  function runCypher(text) {
    page('query');
    state.answer = `cypher:${text}`;
    syncUrl(false);
    askBox.editor.value = text;
    try {
      showAnswer({ text: 'Your query' }, run(text, state.selected ? { key: state.selected } : null), askBox.qOut);
    } catch (e) {
      askBox.qOut.replaceChildren(el('p', { className: 'error', text: `Relate says: ${e.message}` }));
    }
  }

  function showAnswer(q, rows, target = askBox.out) {
    const keysIn = (v) => [].concat(v).filter((x) => typeof x === 'string' && state.cellMap.has(x));
    const hit = [...new Set(rows.flatMap((r) => Object.values(r).flatMap(keysIn)))];
    const cols = rows.length ? Object.keys(rows[0]) : [];
    const byTitle = new Map(state.books.map((b) => [b.title, b.short]));
    const fmtCell = (v, col) => {
      if (Array.isArray(v) && v.every((x) => byTitle.has(x))) return v.map((x) => byTitle.get(x)).join(', ');
      if (typeof v === 'string' && byTitle.has(v)) return byTitle.get(v);
      if (typeof v === 'string' && (col === 'line_item' || col === 'reads_like') && explain(v)) {
        return el('span', { className: 'explained', title: explain(v) }, v);
      }
      if (Array.isArray(v)) return el('span', {}, v.slice(0, 8).flatMap((x, i) => [i ? ', ' : '', fmtCell(x)]).concat(v.length > 8 ? [` +${v.length - 8}`] : []));
      if (typeof v === 'string' && state.cellMap.has(v)) {
        const book = state.books.find((x) => x.id === v.slice(0, v.indexOf('::')));
        const b = el('button', { type: 'button', className: 'cell-chip', title: book?.title || '' },
          [...(state.books.length > 1 ? [el('small', { text: book?.short || '' })] : []), addrOf(v)]);
        b.addEventListener('click', () => select(v));
        return b;
      }
      if (typeof v === 'string' && /^-?\d+(\.\d+)?(e[+-]?\d+)?$/i.test(v)) return full(Number(v));
      if (typeof v === 'number') return full(v);
      if (typeof v === 'boolean') return v ? 'yes' : 'no';
      return v ?? '';
    };
    if (target === askBox.out) {
      askBox.fold.open = false;
      askBox.foldLabel.textContent = `More questions (${QUESTIONS.length})`;
    }
    const toMap = target === askBox.qOut && hit.length
      ? (() => { const b = el('button', { type: 'button', className: 'btn btn-quiet', text: `Show these ${hit.length} cells on the map` }); b.addEventListener('click', () => showHits(hit)); return [b]; })() : [];
    target.replaceChildren(
      ...(q.text ? [el('p', { className: 'answer-q', text: q.text })] : []),
      el('p', { className: 'answer-head' }, [el('b', { text: `${rows.length} row${rows.length === 1 ? '' : 's'}` }),
        hit.length ? ` · ${hit.length} cell${hit.length > 1 ? 's' : ''} lit on the map` : '']),
      ...(q.why ? [el('p', { className: 'pane-small', text: q.why })] : []),
      rows.length ? el('div', { className: 'answer-scroll' }, el('table', { className: 'answer-table', 'data-rows': String(rows.length) }, [
        el('thead', {}, el('tr', {}, cols.map((c) => el('th', { text: c.replace(/_/g, ' ') })))),
        el('tbody', {}, rows.slice(0, 200).map((r) => el('tr', {}, cols.map((c) => el('td', {}, fmtCell(r[c], c)))))),
      ])) : el('p', { className: 'pane-empty', text: 'No rows.' }),
      ...toMap,
    );
    const hitBooks = new Set(hit.map((k) => k.slice(0, k.indexOf('::'))));
    markHits(hit);
    if (hit.length) {
      const books = hitBooks;
      if (books.size === 1 && state.active !== [...books][0]) showFlow([...books][0]);
      if (state.active) light(hit.filter((k) => k.startsWith(`${state.active}::`)), state.selected);
    }
  }

  function showHits(hit) {
    const books = new Set(hit.map((k) => k.slice(0, k.indexOf('::'))));
    if (books.size === 1) { const b = [...books][0]; if (state.active !== b) showFlow(b); light(hit, null); } else { showFolder(); markHits(hit); }
    page('overview');
  }

  function page(name, push = true) {
    if (!PAGES.includes(name)) name = 'overview';
    state.tab = name;
    root.setAttribute('data-tab', name);
    root.querySelectorAll('.app-tab').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.page === name)));
    root.querySelectorAll('.app-panel').forEach((p) => { p.hidden = p.dataset.panel !== name; });
    if (name === 'schema') renderSchemaPage();
    if (name === 'status') renderStatus();
    syncUrl(push);
  }

  function buildQuery(runBtn) {
    askBox.qOut = el('div', { className: 'answer query-answer', 'aria-live': 'polite' });
    const refBtn = el('button', { type: 'button', className: 'btn btn-quiet', text: 'Query reference' });
    refBtn.addEventListener('click', () => { ui.queryRef.hidden = !ui.queryRef.hidden; if (!ui.queryRef.hidden) renderRef('schema'); });
    const examples = el('div', { className: 'examples' }, [el('span', { text: 'Try an example:' }), ...QUESTIONS.map((q) => {
      const b = el('button', { type: 'button', className: 'chip', text: q.text });
      b.addEventListener('click', () => ask(q.id, 'query'));
      return b;
    })]);
    askBox.editor.rows = 9;
    ui.queryMain.replaceChildren(
      el('h2', { text: 'Query your graph with Cypher' }),
      el('p', { className: 'pane-small', text: 'Exact, repeatable answers, run by Relate in this tab. $key is the number selected on the map.' }),
      el('div', { className: 'query-tools' }, [refBtn]),
      el('div', { className: 'editor-box' }, [askBox.editor,
        el('div', { className: 'editor-bar' }, [el('span', { className: 'pane-small', text: '⌘/Ctrl + Enter to run.' }), runBtn])]),
      examples, askBox.qOut);
    runBtn.textContent = 'Run query';
  }

  function renderRef(which) {
    const tabs = el('div', { className: 'ref-tabs' }, ['schema', 'syntax'].map((t) => {
      const b = el('button', { type: 'button', className: 'ref-tab', 'aria-selected': String(t === which), text: t === 'schema' ? 'Schema' : 'Cypher syntax' });
      b.addEventListener('click', () => renderRef(t));
      return b;
    }));
    const close = el('button', { type: 'button', className: 'ref-close', 'aria-label': 'Close the reference', text: '×' });
    close.addEventListener('click', () => { ui.queryRef.hidden = true; });
    const insert = (text) => { askBox.editor.value = text; askBox.editor.focus(); };
    let body;
    if (which === 'schema') {
      body = el('div', {}, run(Q.schemaNodes).map((r) => {
        const keys = run(`MATCH (n:${r.label}) RETURN keys(n) AS k LIMIT 1`)[0]?.k || [];
        const b = el('button', { type: 'button', className: 'ref-entity' }, [el('b', { text: r.label }), el('span', { text: ` ${r.n.toLocaleString('en-US')}` }),
          el('small', { text: keys.filter((k) => k !== 'embedding').join(', ') })]);
        b.addEventListener('click', () => insert(STARTERS[r.label] || `MATCH (n:${r.label}) RETURN n LIMIT 10`));
        return b;
      }));
    } else {
      body = el('div', {}, SYNTAX.map(([code, words]) => {
        const b = el('button', { type: 'button', className: 'ref-snippet', title: 'Put it in the editor' }, [el('code', { text: code }), el('span', { text: words })]);
        b.addEventListener('click', () => insert(code));
        return b;
      }));
    }
    ui.queryRef.replaceChildren(el('div', { className: 'ref-head' }, [el('h3', { text: 'Query reference' }), close]), tabs, body,
      el('p', { className: 'pane-small', text: 'Relate speaks openCypher with Cypher 25 additions: quantified paths, SHORTEST, SEARCH.' }));
  }

  function renderSummary() {
    if (!ui.summary) return;
    const n = (q) => run(q)[0].n;
    const rows = [
      ['Inputs', n(`MATCH (c:Cell) WHERE (c)-[:FEEDS]->() AND NOT ()-[:FEEDS]->(c) AND ${FILLED} RETURN count(c) AS n`), 'input'],
      ['Formulas', n('MATCH (c:Cell) WHERE (c)-[:FEEDS]->() AND ()-[:FEEDS]->(c) RETURN count(c) AS n'), 'formula'],
      ['Totals', n('MATCH (c:Cell) WHERE ()-[:FEEDS]->(c) AND NOT (c)-[:FEEDS]->() RETURN count(c) AS n'), 'total'],
      ['Line items', n('MATCH (i:Item) RETURN count(i) AS n'), 'item'],
      ['Problems', [...state.problems.keys()].length, 'problem'],
      ['Locked', n('MATCH (d:Decision) RETURN count(d) AS n'), 'lock'],
    ];
    const cells = n(`MATCH (c:Cell) WHERE ${FILLED} RETURN count(c) AS n`);
    ui.summary.replaceChildren(el('p', { className: 'sum-title', text: 'On your map' }),
      el('p', { className: 'sum-big' }, [el('b', { text: cells.toLocaleString('en-US') }), ' cells']),
      el('p', { className: 'pane-small', text: `in ${state.books.length} file${state.books.length > 1 ? 's' : ''}, ${state.books.reduce((s, b) => s + b.sheets.length, 0)} sheets` }),
      el('ul', { className: 'sum-rows' }, rows.map(([label, v, kind]) => el('li', { 'data-kind': kind }, [el('span', { text: label }), el('b', { text: v.toLocaleString('en-US') })]))),
      (() => { const b = el('button', { type: 'button', className: 'link-btn', text: 'See how it connects' }); b.addEventListener('click', () => page('schema')); return b; })());
  }

  function renderSchemaPage(focus = null) {
    const nodes = run(Q.schemaNodes);
    const rels = run(Q.schemaRels);
    const POS = { Workbook: [120, 110], Sheet: [330, 110], Cell: [560, 250], Item: [820, 130], Decision: [820, 380] };
    let extra = 0;
    const at = (label) => POS[label] || (POS[label] = [160 + 180 * extra++, 420]);
    const maxN = Math.max(...nodes.map((r) => r.n));
    const radius = (label) => { const r = nodes.find((x) => x.label === label); return Math.max(46, 8 * label.length / 1.6) + 18 * Math.sqrt((r?.n || 1) / maxN); };
    const g = svg('g');
    for (const r of rels) {
      const [x1, y1] = at(r.from), [x2, y2] = at(r.to);
      if (r.from === r.to) {
        const rr = radius(r.from);
        g.append(svg('path', { class: 'schema-link', d: `M${x1 - 20},${y1 - rr + 4} C${x1 - 70},${y1 - rr - 90} ${x1 + 70},${y1 - rr - 90} ${x1 + 20},${y1 - rr + 4}` }),
          svg('text', { class: 'schema-rel', x: x1, y: y1 - rr - 72, 'text-anchor': 'middle' }, `${r.rel} ${r.n.toLocaleString('en-US')}`));
      } else {
        g.append(svg('line', { class: 'schema-link', x1, y1, x2, y2 }),
          svg('text', { class: 'schema-rel', x: (x1 + x2) / 2, y: (y1 + y2) / 2 - 8, 'text-anchor': 'middle' }, `${r.rel} ${r.n.toLocaleString('en-US')}`));
      }
    }
    for (const r of nodes) {
      const [x, y] = at(r.label);
      const node = svg('g', { class: 'schema-node', transform: `translate(${x},${y})`, tabindex: '0', role: 'button', 'data-label': r.label,
        'aria-label': `${r.label}, ${r.n}`, ...(focus === r.label ? { 'aria-pressed': 'true' } : {}) }, [
        svg('circle', { r: radius(r.label) }),
        svg('text', { class: 'schema-name', y: 4, 'text-anchor': 'middle' }, r.label),
        svg('text', { class: 'schema-count', y: radius(r.label) + 20, 'text-anchor': 'middle' }, r.n.toLocaleString('en-US')),
      ]);
      const open = () => renderSchemaPage(r.label);
      node.addEventListener('click', open);
      node.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
      g.append(node);
    }
    ui.schemaCanvas.replaceChildren(svg('svg', { viewBox: '0 0 960 500', class: 'schema-svg', role: 'img', 'aria-label': 'The kinds of node in the graph and how they link' }, g));
    const label = focus || 'Cell';
    // Cell nodes include the empty cells that ranges read; the page's other counts cover only filled cells.
    const cellCountNote = (l, n) => {
      if (l !== 'Cell') return `${n.toLocaleString('en-US')} in the graph`;
      const filled = run(`MATCH (c:Cell) WHERE ${FILLED} RETURN count(c) AS n`)[0].n;
      return `${n.toLocaleString('en-US')} in the graph: ${filled.toLocaleString('en-US')} hold a value; ${(n - filled).toLocaleString('en-US')} are empty cells a range reads`;
    };
    const count = nodes.find((r) => r.label === label)?.n || 0;
    const keys = (run(`MATCH (n:${label}) RETURN keys(n) AS k LIMIT 1`)[0]?.k || []).filter((k) => k !== 'embedding');
    const hasVec = run(`MATCH (n:${label}) WHERE n.embedding IS NOT NULL RETURN count(n) AS n`)[0]?.n;
    const mine = rels.filter((r) => r.from === label || r.to === label);
    const runIt = el('button', { type: 'button', className: 'btn', text: 'Run it' });
    runIt.addEventListener('click', () => runCypher(STARTERS[label] || `MATCH (n:${label}) RETURN n LIMIT 10`));
    ui.schemaDetail.replaceChildren(
      el('h3', { text: label }), el('p', { className: 'pane-small', text: cellCountNote(label, count) }),
      el('h4', { text: 'Properties' }), el('p', { className: 'props' }, keys.map((k) => el('code', { text: k })).concat(hasVec ? [el('code', { text: `embedding (vector, ${DIMS})` })] : [])),
      el('h4', { text: 'Links' }), el('ul', { className: 'links-list' }, mine.map((r) => el('li', {}, [el('code', { text: `(:${r.from})-[:${r.rel}]->(:${r.to})` }), ` ${r.n.toLocaleString('en-US')}`]))),
      el('h4', { text: 'A query to start from' }), el('pre', {}, el('code', { text: STARTERS[label] || `MATCH (n:${label}) RETURN n LIMIT 10` })), runIt,
    );
    root.setAttribute('data-schema', label);
  }

  function renderStatus() {
    const lines = (id) => run('MATCH (c:Cell {book: $id})-[:IS]->(i:Item) RETURN count(DISTINCT i) AS n', { id })[0].n;
    const locks = new Set(run(Q.locked).map((r) => r.key));
    const rows = state.books.map((b) => {
      const c = counts(b.id);
      return el('tr', { 'data-book': b.id }, [el('th', { scope: 'row' }, [el('b', { text: b.title }), el('small', { text: b.sheets.join(', ') })]),
        el('td', { text: b.cells.toLocaleString('en-US') }), el('td', { text: String(b.edges) }), el('td', { text: String(lines(b.id)) }),
        el('td', { text: String(c.probs) }), el('td', { text: String([...locks].filter((k) => k.startsWith(`${b.id}::`)).length) }),
        el('td', { text: b.lastSaved ? day(b.lastSaved) : '—' }),
        el('td', {}, el('span', { className: `state ${b.saved ? 'on' : ''}`, text: b.saved ? `Saved${b.added ? `, added ${addedOn(b.added)}` : ''}` : 'Sample' }))]);
    });
    const search = root.getAttribute('data-search');
    const vecs = run('MATCH (i:Item) WHERE i.embedding IS NOT NULL RETURN count(i) AS n')[0].n;
    const engine = (name, on, words) => el('li', {}, [el('span', { className: `state ${on ? 'on' : ''}`, text: on ? 'On' : 'Off' }), el('b', { text: name }), ` ${words}`]);
    const forget = el('button', { type: 'button', className: 'btn btn-quiet', text: 'Forget what this browser saved' });
    forget.addEventListener('click', async () => { await store.run('MATCH (n) DETACH DELETE n'); location.reload(); });
    ui.statusPage.replaceChildren(
      el('h2', { text: 'Files' }),
      el('p', { className: 'pane-small', text: 'Every file in the graph. Sample files come with the page; saved files are ones you added, kept in this browser.' }),
      el('div', { className: 'answer-scroll' }, el('table', { className: 'status-table' }, [
        el('thead', {}, el('tr', {}, ['File', 'Cells', 'Formula links', 'Line items', 'Problems', 'Locked', 'Last saved', 'Kept'].map((h) => el('th', { scope: 'col', text: h })))),
        el('tbody', {}, rows)])),
      el('h2', { text: 'Engines' }),
      el('ul', { className: 'engines' }, [
        engine('Relate graph in this tab', true, `WebAssembly. ${run('MATCH (n) RETURN count(n) AS n')[0].n.toLocaleString('en-US')} nodes, ${run('MATCH ()-[r]->() RETURN count(r) AS n')[0].n.toLocaleString('en-US')} relationships.`),
        engine('Saved store', store.ok, store.ok ? 'Relate on the browser\'s private file system (opfs://cellwise), in a worker. Files you add and numbers you lock live here.' : `Not available here (${store.reason}).`),
        engine('Language model', search === 'ready', search === 'ready' ? 'all-MiniLM-L6-v2, running in this tab. No text leaves the machine.' : search === 'loading' ? 'Loading in this tab…' : 'Off.'),
        engine('Vector index', vecs > 0, `item_vec: ${vecs.toLocaleString('en-US')} line items, 384 dimensions, cosine.${state.vectorsRestored ? ` ${state.vectorsRestored.toLocaleString('en-US')} restored from this browser, ${(state.vectorsComputed || 0).toLocaleString('en-US')} computed now.` : ''}`),
        engine('Answer cache', store.ok, store.ok ? 'First questions are kept in this browser with the graph they were asked of; a change to the files or a lock means a fresh run.' : 'Off, without the saved store.'),
        engine('Full-text index', vecs > 0, 'item_text: line item names.'),
      ]),
      forget);
  }

  function markHits(hit) {  // on the folder view: how many of the answer's cells each file holds
    state.hits = hit;
    const per = new Map();
    for (const k of hit) { const b = k.slice(0, k.indexOf('::')); per.set(b, (per.get(b) || 0) + 1); }
    ui.canvas.querySelectorAll('.book-node').forEach((n) => {
      const count = per.get(n.dataset.book) || 0;
      n.setAttribute('data-hit-count', String(count));
      n.querySelector('.hit-badge text').textContent = count ? `${count} in the answer` : '';
    });
  }

  function tab(name) {
    root.querySelectorAll('.side-tab').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.tab === name)));
    ui.cellPane.hidden = name !== 'cell';
    ui.askPane.hidden = name !== 'ask';
  }

  // ---- wiring -----------------------------------------------------------------------------------
  root.querySelectorAll('.side-tab').forEach((t) => t.addEventListener('click', () => tab(t.dataset.tab)));
  root.querySelectorAll('.app-tab').forEach((t) => t.addEventListener('click', () => page(t.dataset.page)));
  setupAI();
  for (const input of document.querySelectorAll('#map-files-input, #map-drop-input')) {
    input.addEventListener('change', () => { if (input.files.length) { page('overview'); addFiles([...input.files]); } input.value = ''; });
  }
  const drop = root.querySelector('.map-drop');
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.setAttribute('data-over', ''); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, () => drop.removeAttribute('data-over')));
  drop.addEventListener('drop', (e) => { e.preventDefault(); if (e.dataTransfer.files.length) addFiles([...e.dataTransfer.files]); });

  ui.status.textContent = 'Building the graph in this tab…';
  await loadFolder();
  const restored = await restore();
  await loadShortcuts();
  if (restored?.files) recheck();
  buildAsk();
  showFolder();
  tab('ask');
  ui.status.textContent = `${state.books.length} files, ${run(`MATCH (c:Cell) WHERE ${FILLED} RETURN count(c) AS n`)[0].n.toLocaleString('en-US')} cells, built into Relate in this tab. Nothing uploaded.`;
  renderSaved();
  const searchReady = enableSearch();

  async function applyScript(script) {
    state.restoring = true;
    try {
      for (const step of (script || '').split(/,(?=(?:book|view|select|try|lock|ask|pair|cypher|search|add|ai):)/).filter(Boolean)) {
        const i = step.indexOf(':');
        const verb = step.slice(0, i), arg = step.slice(i + 1);
        const inActive = (addr) => [...state.cellMap.keys()].find((k) => k.startsWith(`${state.active}::`) && addrOf(k) === addr);
        if (verb === 'add') {
          const buf = await fetch(arg).then((r) => r.arrayBuffer());
          await addFiles([{ name: arg.split('/').pop(), arrayBuffer: async () => buf }]);
        } else if (verb === 'search') { await searchReady; await search(arg); }
        else if (verb === 'ai') { await askLocal(arg); }
        else if (verb === 'ask' && arg === 'alike') { await searchReady; ask(arg); }
        else if (verb === 'book') showFlow(arg);
        else if (verb === 'view') setView(arg);
        else if (verb === 'try' && inActive(arg.split('=')[0])) tryValue(inActive(arg.split('=')[0]), Number(arg.split('=')[1]));
        else if (verb === 'select' && inActive(arg)) select(inActive(arg));
        else if (verb === 'lock' && inActive(arg)) lock(inActive(arg));
        else if (verb === 'ask') ask(arg);
        else if (verb === 'pair') askPair(...arg.split('|'));
        else if (verb === 'cypher') runCypher(arg);
      }
    } finally {
      state.restoring = false;
    }
  }

  function clearAnswer() {
    state.answer = null;
    askBox.out.replaceChildren();
    askBox.list.querySelectorAll('.question').forEach((b) => b.removeAttribute('aria-pressed'));
    askBox.fold.open = true;
    askBox.foldLabel.textContent = 'Questions to ask the graph';
    markHits([]);
  }

  window.addEventListener('popstate', async () => {
    const script = new URLSearchParams(location.search).get('map') || '';
    const hashTab = PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : 'overview';
    if (hashTab !== state.tab) { state.restoring = true; page(hashTab, false); state.restoring = false; }
    if (script === scriptNow()) return;
    state.restoring = true;
    clearAnswer();
    showFolder();
    await applyScript(script);
    root.setAttribute('data-restored', script);
  });

  await applyScript(initialScript);
  const startTab = PAGES.includes(location.hash.slice(1)) ? location.hash.slice(1) : state.tab;  // a script's last view wins
  page(startTab, false);
  history.replaceState({ map: scriptNow() }, '', location.href);
  root.setAttribute('data-map-ready', 'true');
}

main().catch((e) => {
  const root = document.getElementById('map');
  root?.setAttribute('data-map-error', e.message);
  const s = root?.querySelector('.map-status');
  if (s) s.textContent = `Couldn't build the graph (${e.message}).`;
});
