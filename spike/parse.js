// Spike: can we turn Enron workbooks into a cell dependency graph, and how often
// does a numeric literal inside a formula feed a downstream total?
const XLSX = require('xlsx');
const fs = require('fs');
const path = require('path');

const dir = process.argv[2];
const out = { files: [], totals: {} };
const RANGE_CAP = 5000;

function colNum(c) { let n = 0; for (const ch of c) n = n * 26 + (ch.charCodeAt(0) - 64); return n; }
function colStr(n) { let s = ''; while (n > 0) { const m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); } return s; }

// Returns {refs:[{sheet, a1}], literals:[number], funcs:[name], capped:boolean}
function analyse(formula, curSheet, sheetNames) {
  let f = formula.replace(/"[^"]*"/g, '""'); // drop string literals
  const refs = []; let capped = false;
  const refRe = /(?:(?:'([^']+)'|([A-Za-z0-9_.]+))!)?\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?/g;
  let m; const spans = [];
  while ((m = refRe.exec(f))) {
    const sheet = m[1] || m[2] || curSheet;
    if ((m[1] || m[2]) && !sheetNames.has(sheet)) { spans.push([m.index, refRe.lastIndex]); continue; } // external/unknown
    const c1 = colNum(m[3]), r1 = +m[4];
    if (m[5]) {
      const c2 = colNum(m[5]), r2 = +m[6];
      const n = (Math.abs(c2 - c1) + 1) * (Math.abs(r2 - r1) + 1);
      if (n > RANGE_CAP) { capped = true; }
      else for (let c = Math.min(c1, c2); c <= Math.max(c1, c2); c++)
        for (let r = Math.min(r1, r2); r <= Math.max(r1, r2); r++) refs.push({ sheet, a1: colStr(c) + r });
    } else refs.push({ sheet, a1: m[3] + m[4] });
    spans.push([m.index, refRe.lastIndex]);
  }
  // blank out refs, then find numeric literals and function names
  let g = f.split('');
  for (const [a, b] of spans) for (let i = a; i < b; i++) g[i] = ' ';
  g = g.join('');
  const funcs = [...g.matchAll(/([A-Z][A-Z0-9.]*)\(/g)].map(x => x[1]);
  // literals used in arithmetic, not function arguments like ROUND(x,2): require an operator neighbour
  const literals = [...g.matchAll(/(?<=[*\/+\-^]\s*)(\d+\.?\d*)|(\d+\.?\d*)(?=\s*[*\/+\-^])/g)]
    .map(x => parseFloat(x[1] || x[2])).filter(v => !isNaN(v));
  return { refs, literals, funcs, capped };
}

for (const file of fs.readdirSync(dir).filter(f => /\.xlsx?$/i.test(f))) {
  const rec = { file, ok: false };
  try {
    const wb = XLSX.readFile(path.join(dir, file), { cellFormula: true, cellNF: false, cellStyles: false });
    const names = new Set(wb.SheetNames);
    const nodes = new Map(); // key -> {formula, lits}
    const edges = []; let formulaCells = 0, capped = 0; const funcs = {};
    for (const sn of wb.SheetNames) {
      const ws = wb.Sheets[sn];
      for (const addr of Object.keys(ws)) {
        if (addr[0] === '!') continue;
        const cell = ws[addr]; const key = sn + '!' + addr;
        if (!nodes.has(key)) nodes.set(key, {});
        if (cell.f) {
          formulaCells++;
          const a = analyse(cell.f, sn, names);
          if (a.capped) capped++;
          a.funcs.forEach(fn => funcs[fn] = (funcs[fn] || 0) + 1);
          const meaningful = a.literals.filter(v => ![0, 1, 2, 100, 1000, 12, 24, 60, 365].includes(v));
          nodes.get(key).formula = cell.f; nodes.get(key).lits = meaningful;
          for (const r of a.refs) edges.push([r.sheet + '!' + r.a1, key]);
        }
      }
    }
    // downstream reach from each hard-coded formula cell; does it feed a sink (a total nothing else uses)?
    const out_ = new Map();
    for (const [s, t] of edges) { if (!out_.has(s)) out_.set(s, []); out_.get(s).push(t); }
    let hardcodes = 0, hardcodesFeedingTotal = 0, maxDepth = 0;
    for (const [key, n] of nodes) {
      if (!n.formula || !n.lits || n.lits.length === 0) continue;
      hardcodes++;
      // BFS
      const seen = new Set([key]); let frontier = [key], depth = 0, sinkReached = false;
      while (frontier.length && depth < 50) {
        const next = [];
        for (const u of frontier) for (const v of out_.get(u) || []) if (!seen.has(v)) {
          seen.add(v); next.push(v);
          if (!(out_.get(v) || []).length) sinkReached = true;
        }
        if (next.length) depth++;
        frontier = next;
      }
      maxDepth = Math.max(maxDepth, depth);
      if (sinkReached && depth >= 2) hardcodesFeedingTotal++;
    }
    Object.assign(rec, { ok: true, sheets: wb.SheetNames.length, cells: nodes.size, formulaCells, edges: edges.length,
      cappedRanges: capped, hardcodes, hardcodesFeedingTotal, maxDepth, topFuncs: Object.entries(funcs).sort((a, b) => b[1] - a[1]).slice(0, 5).map(x => x[0]) });
  } catch (e) { rec.error = String(e.message || e).slice(0, 120); }
  out.files.push(rec);
}
const ok = out.files.filter(f => f.ok);
const withF = ok.filter(f => f.formulaCells > 0);
out.totals = {
  files: out.files.length, parsed: ok.length, failed: out.files.length - ok.length,
  withFormulas: withF.length,
  withHardcodeFeedingTotal: withF.filter(f => f.hardcodesFeedingTotal > 0).length,
  maxEdges: Math.max(...ok.map(f => f.edges)), medianFormulaCells: withF.map(f => f.formulaCells).sort((a, b) => a - b)[Math.floor(withF.length / 2)],
};
fs.writeFileSync(path.join(path.dirname(dir), 'parse-results.json'), JSON.stringify(out, null, 1));
console.log(JSON.stringify(out.totals, null, 1));
