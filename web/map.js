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

const RELATE_URL = new URL('vendor/relate-wasm/relate.js', import.meta.url).href;
const FOLDER = 'data/folder/';
const SVGNS = 'http://www.w3.org/2000/svg';
const DEFAULT_NOTE = 'Agreed with finance. Ask the owner before changing.';
const MAX_FLOW_NODES = 1500;

const Q = {
  book: 'CREATE (:Workbook {id: $id, title: $title, file: $file})',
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
  savedBooks: 'MATCH (w:Workbook) RETURN w.id AS id, w.title AS title, w.file AS file ORDER BY w.id',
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
RETURN t.key AS total, t.file AS file, t.row_label AS line, count(DISTINCT i) AS inputs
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
    status: root.querySelector('.map-status'),
  };
  const initialScript = new URLSearchParams(location.search).get('map');  // read before any view writes the URL
  const state = { answer: null, restoring: true, books: [], active: null, selected: null, smells: [], problems: new Map(), cellMap: new Map(), lit: new Set() };

  // ---- the address bar: every view is a URL, so refresh, Back and a shared link all land here ----------
  function scriptNow() {
    const parts = [];
    if (state.active) parts.push(`book:${state.active}`);
    if (state.selected) parts.push(`select:${addrOf(state.selected)}`);
    if (state.answer) parts.push(state.answer);
    return parts.join(',');
  }
  function syncUrl(push) {
    if (state.restoring) return;
    const params = new URLSearchParams(location.search);
    const script = scriptNow();
    if ((params.get('map') || '') === script) return;
    if (script) params.set('map', script); else params.delete('map');
    const qs = params.toString();
    history[push ? 'pushState' : 'replaceState']({ map: script }, '', `${location.pathname}${qs ? `?${qs}` : ''}#map`);
  }

  // ---- loading ---------------------------------------------------------------------------------
  let nextId = 0;
  function addBook(wb, { id, title, short = null, persist = false }) {
    const bid = id || `f${++nextId}`;
    const p = `${bid}::`;
    const cells = wb.cells.map((c) => ({ ...c, key: p + c.key, sheet: p + c.sheet }));
    const edges = wb.edges.map((e) => ({ src: p + e.src, dst: p + e.dst }));
    buildGraph(db, cells, edges);
    const sheets = wb.workbook?.sheets?.length ? wb.workbook.sheets : [...new Set(wb.cells.map((c) => c.sheet))];
    const statements = [
      [Q.book, { id: bid, title, file: wb.workbook?.name || title }],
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
    state.books.push({ id: bid, title, short: short || clip(title.replace(/\.(xlsx|xlsm|xls|json)$/i, '').replace(/\.cells$/, ''), 14), cells: cells.length, edges: edges.length, sheets, saved: persist || !!id?.startsWith('f') });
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
      addBook({ workbook: { name: b.file, sheets }, cells, edges }, { id: b.id, title: b.title });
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
  async function embedItems() {
    const todo = run(Q.todoItems);
    if (!todo.length || !state.embed) return;
    const vectors = await state.embed(todo.map((r) => r.name));
    run(Q.setVectors, { rows: todo.map((r, i) => ({ name: r.name, v: vectors[i] })) });
    for (const ix of ['item_vec', 'item_text']) { try { run(`DROP INDEX ${ix} IF EXISTS`); } catch { /* first time */ } }
    run(Q.vecIndex);
    run(Q.textIndex);
  }

  async function enableSearch() {
    root.setAttribute('data-search', 'loading');
    try {
      state.embed = await loadEmbedder();
      await embedItems();
      root.setAttribute('data-search', 'ready');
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
    askBox.list.querySelectorAll('.question').forEach((b) => b.removeAttribute('aria-pressed'));
    askBox.editor.value = `// by meaning ($v is your words, embedded in this tab)\n${Q.byMeaning}\n\n// by words\n${Q.byWords}`;
    showAnswer({ text: `Search: “${text.trim()}”`, why: `Hybrid search: the vector index finds lines that mean "${text}", the full-text index finds lines that use its words, and both lists are fused. Each hit is followed through the graph to its cells.` }, rows);
    root.setAttribute('data-searched', text);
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
      addBook(await parseWorkbookBuffer(f.file, buf), { id: f.file.replace('.cells.json', ''), title: f.title, short: f.short });
    }
    recheck();
  }

  async function addFiles(files) {
    ui.status.textContent = `Reading ${files.length} file${files.length > 1 ? 's' : ''} in this tab…`;
    try {
      for (const file of files) addBook(await parseWorkbookBuffer(file.name, await file.arrayBuffer()), { title: file.name, persist: store.ok });
      recheck();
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
  function renderFiles() {
    ui.files.replaceChildren(...state.books.map((b) => {
      const c = counts(b.id);
      const btn = el('button', { type: 'button', className: 'file-row', 'data-book': b.id,
        ...(state.active === b.id ? { 'aria-current': 'true' } : {}) }, [
        el('span', { className: 'file-title', text: b.title }),
        el('span', { className: 'file-meta', text: `${b.cells.toLocaleString('en-US')} cells · ${b.edges} links` +
          (c.probs ? ` · ${c.probs} problem${c.probs > 1 ? 's' : ''}` : '') + (c.locks ? ` · ${c.locks} locked` : '') }),
      ]);
      btn.addEventListener('click', () => showFlow(b.id));
      return btn;
    }));
    root.setAttribute('data-books', String(state.books.length));
  }
  function renderSchema() {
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
    root.setAttribute('data-view', 'flow');
    const edges = run(Q.flow, { id });
    const keys = [...new Set(edges.flatMap((e) => [e.src, e.dst]))].slice(0, MAX_FLOW_NODES);
    root.setAttribute('data-nodes', String(keys.length));
    const back = el('button', { type: 'button', className: 'crumb-back', text: `All ${state.books.length} files` });
    back.addEventListener('click', showFolder);
    ui.crumb.replaceChildren(back, el('span', { className: 'crumb-sep', text: '/' }), el('span', { text: book.title }),
      el('span', { className: 'crumb-hint', text: keys.length ? 'Inputs on the left, totals on the right. Click any number.' : 'This file has no formulas linking its cells.' }));
    const { columns, succs } = layout(keys, edges);
    const NW = 190, NH = 40, CG = 64, RG = 8, PAD = 16;
    const W = Math.max(PAD * 2 + columns.length * NW + (columns.length - 1) * CG, 600);
    const H = PAD * 2 + Math.max(1, ...columns.map((c) => c.length)) * (NH + RG);
    const at = new Map();
    columns.forEach((col, d) => {
      const colH = col.length * (NH + RG);
      col.forEach((k, i) => at.set(k, [PAD + d * (NW + CG), PAD + (H - PAD * 2 - colH) / 2 + i * (NH + RG)]));
    });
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
    ui.canvas.replaceChildren(svg('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: 'map-svg flow-svg', role: 'img',
      'aria-label': `How the numbers in ${book.title} flow into its totals` }, [linkG, nodeG, ...(sheetNote ? [sheetNote] : [])]));
    ui.canvas.scrollTo?.({ top: 0, left: 0 });
    renderFiles();
    renderSchema();
    showCell(null);
    syncUrl(true);
  }

  function light(keys, focus = null) {
    state.lit = new Set(keys);
    ui.canvas.querySelectorAll('.node').forEach((n) => {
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
    const down = run(Q.down, { key });
    const up = run(Q.up, { key });
    light([...down, ...up].map((r) => r.key), key);
    const node = ui.canvas.querySelector(`.node[data-key="${CSS.escape(key)}"]`);
    node?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    showCell(key, { totals: down.filter((r) => r.total).map((r) => r.key), inputs: up.filter((r) => r.input).map((r) => r.key) });
    tab('cell');
    syncUrl(true);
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
    ui.cellPane.replaceChildren(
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
        el('div', { className: 'cell-links' }, rel.inputs.slice(0, 12).map(cellLink)),
      ]) : null,
      probs.length ? el('div', { className: 'rel-block problems-block' }, [el('h4', { text: 'Problems' }),
        ...probs.map((p) => el('p', {}, [el('b', { text: `${p.title}. ` }), p.detail]))]) : null,
      lockBox,
      el('details', { className: 'cypher' }, [el('summary', { text: 'The Relate queries' }),
        el('pre', {}, el('code', { text: `${Q.down}\n\n${Q.up}` }))]),
    );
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
    askBox.details = el('details', { className: 'editor-wrap' }, [
      el('summary', { text: 'The Cypher behind the answer. Edit it, or write your own.' }), askBox.editor,
      el('div', { className: 'editor-bar' }, [runBtn, el('span', { className: 'pane-small', text: 'Runs in Relate, in this tab. ⌘/Ctrl + Enter.' })])]);
    askBox.searchInput = el('input', { type: 'search', className: 'search-input', disabled: '', 'aria-label': 'Search line items',
      placeholder: 'Search by meaning (loading the language model in this tab…)' });
    askBox.searchBtn = el('button', { type: 'submit', className: 'btn', disabled: '', text: 'Search' });
    const form = el('form', { className: 'search-form' }, [askBox.searchInput, askBox.searchBtn]);
    form.addEventListener('submit', (e) => { e.preventDefault(); search(askBox.searchInput.value); });
    ui.askPane.replaceChildren(form, askBox.fold, askBox.out, askBox.details);
  }

  function ask(id) {
    const q = QUESTIONS.find((x) => x.id === id);
    if (!q) return;
    tab('ask');
    state.answer = `ask:${id}`;
    syncUrl(false);
    askBox.list.querySelectorAll('.question').forEach((b) => b.toggleAttribute('aria-pressed', b.dataset.q === id));
    if (q.needs === 'vectors' && root.getAttribute('data-search') !== 'ready') {
      askBox.out.replaceChildren(el('p', { className: 'pane-empty', text: 'The language model is still loading in this tab. Ask again in a moment.' }));
      return;
    }
    if (q.needs === 'cell' && !state.selected) {
      askBox.out.replaceChildren(el('p', { className: 'pane-empty', text: 'Click a number on the map first, then ask again.' }));
      return;
    }
    if (q.smell) {
      const smell = state.smells.find((s) => s.kind === q.smell);
      askBox.editor.value = smell.query.trim();
      showAnswer(q, [...state.problems].filter(([, ps]) => ps.some((p) => p.kind === q.smell))
        .map(([k, ps]) => ({ cell: k, file: state.cellMap.get(k)?.sheet.split('::')[0], problem: ps.find((p) => p.kind === q.smell).detail })));
      return;
    }
    askBox.editor.value = q.cypher;
    try {
      let rows = run(q.cypher, q.needs === 'cell' ? { key: state.selected } : null);
      if (q.keep) rows = rows.filter(q.keep).slice(0, q.limit);
      showAnswer(q, rows);
    } catch (e) {
      askBox.out.replaceChildren(el('p', { className: 'error', text: e.message }));
    }
  }

  function runCypher(text) {
    tab('ask');
    state.answer = `cypher:${text}`;
    syncUrl(false);
    askBox.editor.value = text;
    try {
      showAnswer({ text: 'Your query' }, run(text, state.selected ? { key: state.selected } : null));
    } catch (e) {
      askBox.out.replaceChildren(el('p', { className: 'error', text: `Relate says: ${e.message}` }));
    }
  }

  function showAnswer(q, rows) {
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
    askBox.fold.open = false;
    askBox.foldLabel.textContent = `More questions (${QUESTIONS.length})`;
    askBox.out.replaceChildren(
      ...(q.text ? [el('p', { className: 'answer-q', text: q.text })] : []),
      el('p', { className: 'answer-head' }, [el('b', { text: `${rows.length} row${rows.length === 1 ? '' : 's'}` }),
        hit.length ? ` · ${hit.length} cell${hit.length > 1 ? 's' : ''} lit on the map` : '']),
      ...(q.why ? [el('p', { className: 'pane-small', text: q.why })] : []),
      rows.length ? el('div', { className: 'answer-scroll' }, el('table', { className: 'answer-table', 'data-rows': String(rows.length) }, [
        el('thead', {}, el('tr', {}, cols.map((c) => el('th', { text: c.replace(/_/g, ' ') })))),
        el('tbody', {}, rows.slice(0, 200).map((r) => el('tr', {}, cols.map((c) => el('td', {}, fmtCell(r[c], c)))))),
      ])) : el('p', { className: 'pane-empty', text: 'No rows.' }),
    );
    const hitBooks = new Set(hit.map((k) => k.slice(0, k.indexOf('::'))));
    markHits(hit);
    if (hit.length) {
      const books = hitBooks;
      if (books.size === 1 && state.active !== [...books][0]) showFlow([...books][0]);
      if (state.active) light(hit.filter((k) => k.startsWith(`${state.active}::`)), state.selected);
    }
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
  const input = root.querySelector('#map-files-input');
  input.addEventListener('change', () => { if (input.files.length) addFiles([...input.files]); input.value = ''; });
  const drop = root.querySelector('.map-drop');
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.setAttribute('data-over', ''); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, () => drop.removeAttribute('data-over')));
  drop.addEventListener('drop', (e) => { e.preventDefault(); if (e.dataTransfer.files.length) addFiles([...e.dataTransfer.files]); });

  ui.status.textContent = 'Building the graph in this tab…';
  await loadFolder();
  const restored = await restore();
  if (restored?.files) recheck();
  buildAsk();
  showFolder();
  tab('ask');
  ui.status.textContent = `${state.books.length} files, ${run('MATCH (c:Cell) RETURN count(c) AS n')[0].n.toLocaleString('en-US')} cells, built into Relate in this tab. Nothing uploaded.`;
  renderSaved();
  const searchReady = enableSearch();

  async function applyScript(script) {
    state.restoring = true;
    try {
      for (const step of (script || '').split(/,(?=(?:book|select|lock|ask|pair|cypher|search|add):)/).filter(Boolean)) {
        const i = step.indexOf(':');
        const verb = step.slice(0, i), arg = step.slice(i + 1);
        const inActive = (addr) => [...state.cellMap.keys()].find((k) => k.startsWith(`${state.active}::`) && addrOf(k) === addr);
        if (verb === 'add') {
          const buf = await fetch(arg).then((r) => r.arrayBuffer());
          await addFiles([{ name: arg.split('/').pop(), arrayBuffer: async () => buf }]);
        } else if (verb === 'search') { await searchReady; await search(arg); }
        else if (verb === 'ask' && arg === 'alike') { await searchReady; ask(arg); }
        else if (verb === 'book') showFlow(arg);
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
    if (script === scriptNow()) return;  // only the section anchor changed
    state.restoring = true;
    clearAnswer();
    showFolder();
    await applyScript(script);
    root.setAttribute('data-restored', script);
  });

  await applyScript(initialScript);
  history.replaceState({ map: scriptNow() }, '', location.href);
  root.setAttribute('data-map-ready', 'true');
}

main().catch((e) => {
  const root = document.getElementById('map');
  root?.setAttribute('data-map-error', e.message);
  const s = root?.querySelector('.map-status');
  if (s) s.textContent = `Couldn't build the graph (${e.message}).`;
});
