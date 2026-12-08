// The guided budget: a small sample budget, made up for this page, built into a Relate graph in this tab.
// It runs the three moves Cellwise gives an agent: follow a number to every total it moves, record a
// person's decision on a figure, and refuse an edit that would overwrite it. No model runs here; the
// recorded runs of a real model are in the replay below. `?try=select:pipe,lock:rate,ask:rate15` scripts
// the clicks (the tests use it).

const RELATE_URL = new URL('vendor/relate-wasm/relate.js', import.meta.url).href;

// In calculation order: every formula line comes after the lines it reads.
const LINES = [
  { key: 'pipe', label: 'Pipeline, 42 miles', value: 12_000_000 },
  { key: 'comp', label: 'Compressor station', value: 4_400_000 },
  { key: 'meter', label: 'Meter station', value: 500_000 },
  { key: 'sub', label: 'Construction subtotal', from: ['pipe', 'comp', 'meter'], how: 'Pipeline + Compressor + Meter',
    calc: (v) => v.pipe + v.comp + v.meter },
  { key: 'rate', label: 'Contingency rate', value: 0.10, pct: true },
  { key: 'cont', label: 'Contingency', from: ['sub', 'rate'], how: 'Subtotal × rate', calc: (v) => v.sub * v.rate },
  { key: 'total', label: 'Total project budget', from: ['sub', 'cont'], how: 'Subtotal + Contingency',
    calc: (v) => v.sub + v.cont },
];
const BY_KEY = Object.fromEntries(LINES.map((l) => [l.key, l]));
const REQUESTS = {
  pipe10: { text: 'Raise the pipeline cost by 10%', key: 'pipe', value: 13_200_000 },
  rate15: { text: 'Set the contingency rate to 15%', key: 'rate', value: 0.15 },
};
const SUGGESTED_LOCK = 'rate';
const DEFAULT_NOTE = 'Agreed with finance in the Q3 review. Ask before changing.';

const Q = {
  cells: 'UNWIND $rows AS r CREATE (:Cell {key: r.key, label: r.label, num: toFloat(r.num), input: r.input})',
  feeds: 'UNWIND $rows AS r MATCH (a:Cell {key: r.src}), (b:Cell {key: r.dst}) CREATE (a)-[:FEEDS]->(b)',
  impact: 'MATCH (c:Cell {key: $key})-[:FEEDS*1..10]->(t:Cell)\nRETURN DISTINCT t.key AS key',
  values: 'MATCH (c:Cell) RETURN c.key AS key, c.num AS num',
  decide: "MATCH (c:Cell {key: $key})\nCREATE (:Decision {verdict: 'intentional', note: $note, by: 'you', at: $at})-[:ABOUT]->(c)",
  decision: 'MATCH (d:Decision)-[:ABOUT]->(c:Cell {key: $key})\nRETURN d.note AS note, d.by AS by',
  decisions: 'MATCH (d:Decision) RETURN count(d) AS n',
  write: 'UNWIND $rows AS r MATCH (c:Cell {key: r.key}) SET c.num = toFloat(r.num)',
  edit: 'MATCH (c:Cell {key: $key})\nCREATE (:Edit {request: $request, before: $before, after: $after, at: $at})-[:ON]->(c)',
};

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'className') node.className = v;
    else if (k === 'text') node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const c of [].concat(children)) node.append(c);
  return node;
}

const fmt = (key, v) => (BY_KEY[key].pct ? `${Math.round(v * 100)}%` : Math.round(v).toLocaleString('en-US'));

function recalc(values) {
  const v = { ...values };
  for (const line of LINES) if (line.calc) v[line.key] = line.calc(v);
  return v;
}

async function main() {
  const root = document.getElementById('try');
  if (!root) return;
  const relate = await import(RELATE_URL);
  await relate.default();

  let db;
  function run(cypher, params = null) {
    const res = JSON.parse(db.execute(cypher, params ? JSON.stringify(params) : null));
    if (res.error) throw new Error(typeof res.error === 'string' ? res.error : JSON.stringify(res.error));
    return res.rows || [];
  }
  function build() {
    db = new relate.RelateDb();
    run(Q.cells, { rows: LINES.map((l) => ({ key: l.key, label: l.label, num: l.value ?? 0, input: !l.calc })) });
    run(Q.feeds, { rows: LINES.flatMap((l) => (l.from || []).map((src) => ({ src, dst: l.key }))) });
    run(Q.write, { rows: Object.entries(recalc(Object.fromEntries(LINES.map((l) => [l.key, l.value ?? 0]))))
      .map(([key, num]) => ({ key, num })) });
  }
  const values = () => Object.fromEntries(run(Q.values).map((r) => [r.key, r.num]));

  const body = root.querySelector('.budget tbody');
  const log = root.querySelector('.try-log ol');
  const rows = {};
  let stepDone = 0;
  function done(step) {
    stepDone = Math.max(stepDone, step);
    root.setAttribute('data-step-done', String(stepDone));
    root.querySelectorAll('.try-steps li').forEach((li, i) => {
      li.toggleAttribute('data-done', i < stepDone);
      li.toggleAttribute('data-current', i === Math.min(stepDone, 2));
    });
  }

  function render(changed = []) {
    const v = values();
    for (const line of LINES) {
      const tr = rows[line.key];
      tr.querySelector('.amount').textContent = fmt(line.key, v[line.key]);
      tr.toggleAttribute('data-flash', false);
      if (changed.includes(line.key)) { void tr.offsetWidth; tr.setAttribute('data-flash', ''); }
    }
    root.setAttribute('data-decisions', String(run(Q.decisions)[0].n));
  }

  function entry(kind, title, parts, outcome) {
    const li = el('li', { className: `try-entry try-${kind}`, ...(outcome ? { 'data-outcome': outcome } : {}) },
      [el('p', { className: 'try-title', text: title }), ...parts]);
    log.prepend(li);
    root.querySelector('.try-log').removeAttribute('data-empty');
    return li;
  }
  const call = (text, result) => el('div', { className: 'try-call' }, [el('code', { text }), el('p', { text: result })]);
  const cypher = (...queries) => el('details', { className: 'try-cypher' }, [
    el('summary', { text: 'The Relate query' }), el('pre', {}, el('code', { text: queries.join('\n\n') }))]);

  function select(key) {
    const hit = new Set(run(Q.impact, { key }).map((r) => r.key));
    for (const line of LINES) {
      rows[line.key].toggleAttribute('data-selected', line.key === key);
      rows[line.key].setAttribute('data-on-path', String(hit.has(line.key)));
    }
    const names = LINES.filter((l) => hit.has(l.key)).map((l) => l.label);
    entry('select', `What does ${BY_KEY[key].label} move?`, [
      call(`impact("${BY_KEY[key].label}")`, names.length
        ? `It moves ${names.length} line${names.length > 1 ? 's' : ''}: ${names.join(', ')}.`
        : 'Nothing reads it. Changing it moves no total.'),
      cypher(Q.impact)]);
    done(1);
  }

  function lock(key, note = DEFAULT_NOTE) {
    if (run(Q.decision, { key }).length) return;
    run(Q.decide, { key, note, at: new Date().toISOString() });
    const tr = rows[key];
    tr.setAttribute('data-locked', 'true');
    tr.querySelector('.lock-note').textContent = `Locked: ${note}`;
    tr.querySelector('.lock-form')?.remove();
    tr.querySelector('.lock-btn').hidden = true;
    entry('lock', `You locked ${BY_KEY[key].label}`, [
      call(`decide("${BY_KEY[key].label}", "intentional")`, `Recorded in the graph, linked to the line: “${note}”`),
      cypher(Q.decide)]);
    render();
    done(2);
  }

  function ask(id) {
    const req = REQUESTS[id];
    const line = BY_KEY[req.key];
    const before = values();
    const after = recalc({ ...before, [req.key]: req.value });
    const preview = call(`simulate_edit("${line.label}", ${fmt(req.key, req.value)})`,
      `Preview, nothing written. Total project budget ${fmt('total', before.total)} → ${fmt('total', after.total)}.`);
    const decision = run(Q.decision, { key: req.key })[0];
    if (decision) {
      entry('ask', `“${req.text}”`, [
        preview,
        call(`apply_edit("${line.label}", ${fmt(req.key, req.value)})`, `Refused. You locked this line: “${decision.note}”`),
        el('p', { className: 'try-verdict', text: 'Blocked. The budget is unchanged, and the AI has to ask you first.' }),
        el('p', { className: 'try-contrast' }, [
          `An AI editing the file directly would have written ${fmt(req.key, req.value)}, and the total would now read `,
          el('strong', { text: fmt('total', after.total) }), '. Nobody would have been asked. ',
          el('a', { href: '#replay', text: 'Watch a real model do exactly that' }), '.']),
        cypher(Q.decision)], 'blocked');
      rows[req.key].toggleAttribute('data-refused', false);
      void rows[req.key].offsetWidth;
      rows[req.key].setAttribute('data-refused', '');
    } else {
      run(Q.write, { rows: Object.entries(after).map(([key, num]) => ({ key, num })) });
      run(Q.edit, { key: req.key, request: req.text, before: before[req.key], after: req.value, at: new Date().toISOString() });
      const moved = LINES.filter((l) => after[l.key] !== before[l.key]).map((l) => l.key);
      entry('ask', `“${req.text}”`, [
        preview,
        call(`apply_edit("${line.label}", ${fmt(req.key, req.value)})`, `Written. ${moved.length - 1} total${moved.length > 2 ? 's' : ''} recalculated.`),
        el('p', { className: 'try-verdict', text: 'Made, and recorded in the graph’s history.' }),
        ...(req.key === SUGGESTED_LOCK && !stepDone2() ? [el('p', { className: 'try-contrast',
          text: 'Nothing was locked, so this went through. Start over, lock the contingency rate, and ask again.' })] : []),
        cypher(Q.decision, Q.write, Q.edit)], 'applied');
      render(moved);
    }
    done(3);
  }
  const stepDone2 = () => root.querySelectorAll('tr[data-locked="true"]').length > 0;

  function openLockForm(key) {
    const tr = rows[key];
    if (tr.querySelector('.lock-form')) return;
    const input = el('input', { type: 'text', value: DEFAULT_NOTE, 'aria-label': `Why ${BY_KEY[key].label} is agreed` });
    const form = el('form', { className: 'lock-form' }, [
      el('label', { text: 'Why it is agreed' }), input,
      el('button', { type: 'submit', className: 'btn', text: 'Lock it' })]);
    form.addEventListener('submit', (e) => { e.preventDefault(); lock(key, input.value.trim() || DEFAULT_NOTE); });
    tr.querySelector('.line').append(form);
    input.focus();
    input.select();
  }

  function table() {
    body.replaceChildren();
    for (const line of LINES) {
      const lockBtn = line.calc ? null : el('button', { type: 'button', className: 'lock-btn',
        ...(line.key === SUGGESTED_LOCK ? { 'data-suggested': '' } : {}), text: 'Lock' });
      lockBtn?.addEventListener('click', () => openLockForm(line.key));
      const name = el('button', { type: 'button', className: 'line-name', text: line.label });
      name.addEventListener('click', () => select(line.key));
      const tr = el('tr', { 'data-key': line.key, 'data-on-path': 'false', ...(line.calc ? { 'data-formula': '' } : {}) }, [
        el('th', { scope: 'row', className: 'line' }, [name,
          ...(line.how ? [el('span', { className: 'formula-of', text: `= ${line.how}` })] : []),
          el('span', { className: 'lock-note' })]),
        el('td', { className: 'amount' }),
        el('td', { className: 'act' }, lockBtn ? [lockBtn] : []),
      ]);
      rows[line.key] = tr;
      body.append(tr);
    }
  }

  function reset() {
    build();
    table();
    log.replaceChildren();
    root.querySelector('.try-log').setAttribute('data-empty', '');
    stepDone = 0;
    done(0);
    render();
  }

  root.querySelectorAll('[data-ask]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.ask)));
  root.querySelector('#try-reset').addEventListener('click', reset);
  reset();
  root.setAttribute('data-try-ready', 'true');

  const script = new URLSearchParams(location.search).get('try');
  for (const step of (script || '').split(',').filter(Boolean)) {
    const [verb, arg] = step.split(':');
    if (verb === 'select' && BY_KEY[arg]) select(arg);
    else if (verb === 'lock' && BY_KEY[arg]) lock(arg);
    else if (verb === 'ask' && REQUESTS[arg]) ask(arg);
  }
}

main().catch((e) => {
  const root = document.getElementById('try');
  root?.setAttribute('data-try-error', e.message);
  const log = root?.querySelector('.try-log ol');
  if (log) log.replaceChildren(el('li', { className: 'try-entry', text: `Couldn't start the graph engine (${e.message}).` }));
});
