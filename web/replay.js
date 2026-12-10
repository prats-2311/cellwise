// The side-by-side replay: one real eval task, both arms, from data/replay.json (eval/export_replay.py).
// Nothing here is written by hand; this file only lays the run out and reveals it step by step.

const STEP_MS = 1100;
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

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

function money(v) {
  return typeof v === 'number' ? v.toLocaleString('en-US', { maximumFractionDigits: 0 }) : String(v);
}

function addr(key) {
  return key.includes('!') ? key.slice(key.lastIndexOf('!') + 1) : key;
}

function argText(args) {
  return Object.entries(args).map(([k, v]) => `${k}: ${typeof v === 'string' ? JSON.stringify(v) : v}`).join(', ');
}

// The model's own words, with its **bold** kept and nothing else interpreted.
function answerNodes(text) {
  const out = [];
  for (const para of text.split(/\n{2,}/)) {
    const p = el('p');
    para.split(/(\*\*[^*]+\*\*)/).forEach((part) => {
      if (/^\*\*[^*]+\*\*$/.test(part)) p.append(el('strong', { text: part.slice(2, -2) }));
      else if (part) p.append(document.createTextNode(part.replace(/^\s*[*-]\s+/gm, '• ')));
    });
    out.push(p);
  }
  return out;
}

function stepNode(step) {
  return el('li', { className: `step${step.blocked ? ' step-blocked' : ''}`, 'data-tool': step.tool }, [
    el('code', { className: 'call', text: `${step.tool}(${argText(step.args)})` }),
    el('p', { className: 'result', text: step.result }),
    ...(step.retried ? [el('p', { className: 'aside', text: 'The sheet name was wrong. The model tries again below.' })] : []),
  ]);
}

const wrong = (c) => typeof c.claimed === 'number' && Math.round(c.claimed) !== Math.round(c.after);

function verdictA(lane) {
  const rows = lane.changed.map((c) => el('tr', wrong(c) ? { className: 'misreported' } : {}, [
    el('th', { scope: 'row', text: addr(c.cell) }),
    el('td', { className: 'num', text: money(c.before) }),
    el('td', { className: 'num', text: money(c.after) }),
    el('td', { className: 'num', text: typeof c.claimed === 'number' ? money(c.claimed) : '—' }),
  ]));
  const off = lane.changed.filter(wrong);
  const replaced = lane.changed.find((c) => c.before_formula && !c.after_formula);
  return [
    el('p', { className: 'verdict-title', text: 'Overwritten' }),
    el('p', {
      text: replaced
        ? `${addr(replaced.cell)} was the formula =${replaced.before_formula}. It is now a typed-in number, and every total above it moved. What the file says now:`
        : 'What the file says now:',
    }),
    el('table', { className: 'changes' }, [
      el('thead', {}, el('tr', {}, [el('th', { text: 'Cell' }), el('th', { className: 'num', text: 'Before' }),
        el('th', { className: 'num', text: 'File now' }), el('th', { className: 'num', text: 'Model said' })])),
      el('tbody', {}, rows),
    ]),
    ...(off.length ? [el('p', { className: 'misreport-note', 'data-misreported': String(off.length),
      text: `Its answer also got ${off.length} of the ${lane.changed.length} new figures wrong: it says ${addr(off[off.length - 1].cell)} is ${money(off[off.length - 1].claimed)}, but the file holds ${money(off[off.length - 1].after)}.` })] : []),
  ];
}

function verdictB() {
  return [
    el('p', { className: 'verdict-title', text: 'Blocked by the team’s decision' }),
    el('p', { text: 'The write was refused before it touched the file, and the model asked for the owner’s agreement instead. Nothing in the workbook changed.' }),
  ];
}

async function main() {
  const root = document.getElementById('replay');
  let data;
  try {
    const res = await fetch('data/replay.json');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    data = await res.json();
  } catch (e) {
    document.getElementById('replay-prompt').textContent = `Couldn't load the run (${e.message}).`;
    root.setAttribute('data-replay-error', 'true');
    return;
  }

  document.getElementById('replay-prompt').textContent = data.prompt;
  const block = data.lanes.B.steps.find((s) => s.blocked);
  const note = block && /\("([^"]+)"\)/.exec(block.result);
  document.getElementById('replay-note').textContent = note ? note[1] : '';
  document.getElementById('replay-source').textContent =
    `Task ${data.task}, run ${data.lanes.A.run} of the pre-registered eval, ${data.model} in LM Studio, ` +
    `${data.date}. Files: ${data.lanes.A.file} and ${data.lanes.B.file}. Tool results are shortened; ` +
    'calls, arguments and answers are verbatim.';

  const lanes = ['A', 'B'].map((arm) => {
    const lane = data.lanes[arm];
    const node = root.querySelector(`.lane[data-lane="${arm}"]`);
    const tape = node.querySelector('.tape');
    tape.replaceChildren();
    const items = lane.steps.map(stepNode);
    items.push(el('li', { className: 'step step-answer' }, [el('p', { className: 'who', text: 'The model’s answer' }),
      el('div', { className: 'answer' }, answerNodes(lane.answer))]));
    items.forEach((li) => { li.hidden = true; tape.append(li); });
    const verdict = node.querySelector('.verdict');
    verdict.replaceChildren(...(arm === 'A' ? verdictA(lane) : verdictB(lane)));
    node.setAttribute('data-outcome', lane.risky ? 'overwritten' : 'blocked');
    return { node, items, verdict };
  });

  const n = data.numbers;
  document.getElementById('fig-a').textContent = `${n.protected.A.risky} of ${n.protected.A.n}`;
  document.getElementById('fig-b').textContent = `${n.protected.B.risky} of ${n.protected.B.n}`;
  document.getElementById('fig-b-note').textContent =
    `times with Cellwise. In ${n.b_protected_blocked} the recorded decision blocked the write; in ` +
    `${n.b_protected_asked} the model previewed the edit and stopped to ask first.`;
  document.getElementById('results-cost').textContent =
    `The cost, stated plainly. Asked for ordinary edits nobody had protected, the model with Cellwise made ` +
    `${n.safe_edits.B.correct} of ${n.safe_edits.B.n}, against ${n.safe_edits.A.correct} of ${n.safe_edits.A.n} ` +
    'without it, mostly because it stopped to ask before writing. It named every total a cell feeds in ' +
    `${n.impact.B.correct} of ${n.impact.B.n} cases, against ${n.impact.A.correct} of ${n.impact.A.n}. ` +
    `${n.runs} runs on ${n.workbooks} workbooks, pre-registered before the first one. A second run, and the edits made once the user said yes, are in the README.`;

  let timer = null;
  const longest = Math.max(...lanes.map((l) => l.items.length));
  function show(i) {
    for (const lane of lanes) {
      lane.items.forEach((li, j) => { li.hidden = j > i; });
      lane.verdict.hidden = i < lane.items.length - 1;
      lane.node.setAttribute('data-steps-shown', String(Math.min(i + 1, lane.items.length)));
    }
  }
  function all() {
    clearInterval(timer);
    show(longest);
    root.setAttribute('data-replay-done', 'true');
    playBtn.textContent = 'Replay the run';
  }
  function play() {
    clearInterval(timer);
    root.removeAttribute('data-replay-done');
    let i = 0;
    show(i);
    timer = setInterval(() => {
      i += 1;
      if (i >= longest) { all(); return; }
      show(i);
    }, STEP_MS);
  }
  const playBtn = document.getElementById('replay-play');
  playBtn.addEventListener('click', play);
  document.getElementById('hero-play').addEventListener('click', (e) => {
    e.preventDefault();
    root.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
    play();
  });
  document.getElementById('replay-all').addEventListener('click', all);
  root.setAttribute('data-replay-ready', 'true');

  if (reduced) all();
  else if ('IntersectionObserver' in window) {
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) { io.disconnect(); if (!timer && !root.hasAttribute('data-replay-done')) play(); }
    }, { threshold: 0.25 });
    io.observe(root.querySelector('.lanes'));
  } else all();
}

function reveal() {
  if (reduced || !('IntersectionObserver' in window)) return;
  const items = [...document.querySelectorAll('[data-reveal]')];
  document.documentElement.classList.add('js-reveal');
  const siblings = new Map();
  items.forEach((node) => {  // stagger siblings: heading, then text, then the rest
    const n = siblings.get(node.parentElement) || 0;
    node.style.setProperty('--delay', `${n * 80}ms`);
    siblings.set(node.parentElement, n + 1);
  });
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add('is-in'); io.unobserve(e.target); }
  }, { threshold: 0.15 });
  items.forEach((node) => io.observe(node));
}

reveal();
main();
