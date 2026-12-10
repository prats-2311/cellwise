// Recompute Excel formulas for the functions real workbooks mostly use: the page's twin of cellwise/recalc.py.
// Anything outside that set throws Unsupported, so a preview says "not recomputed" instead of guessing a number.
import { colToNum, numToCol } from './parse.js';

export class Unsupported extends Error {}
export class EvalError extends Error {}  // an Excel error value such as #DIV/0!

const TOKEN = new RegExp([
  '(?<ws>\\s+)',
  '(?<num>\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?)',
  '(?<str>"(?:[^"]|"")*")',
  "(?<ref>(?:(?:'[^']+'|[A-Za-z0-9_.]+)!)?\\$?[A-Z]{1,3}\\$?\\d+(?::\\$?[A-Z]{1,3}\\$?\\d+)?)(?![A-Za-z0-9_(])",
  '(?<func>[A-Z][A-Z0-9.]*)\\(',
  '(?<bool>TRUE|FALSE)\\b',
  '(?<op><>|<=|>=|[-+*/^&=<>%(),])',
].join('|'), 'y');

function tokens(formula) {
  const out = [];
  let pos = 0;
  while (pos < formula.length) {
    TOKEN.lastIndex = pos;
    const m = TOKEN.exec(formula);
    if (!m) throw new Unsupported(`can't parse ${formula.slice(pos, pos + 12)}`);
    pos = TOKEN.lastIndex;
    const kind = Object.keys(m.groups).find((k) => m.groups[k] !== undefined);
    if (kind !== 'ws') out.push([kind, m.groups[kind]]);
  }
  return out;
}

const isNum = (v) => typeof v === 'number';
function num(v) {
  if (v === null || v === undefined || v === '') return 0;
  if (typeof v === 'boolean') return v ? 1 : 0;
  if (isNum(v)) return v;
  const f = Number(v);
  if (String(v).trim() === '' || Number.isNaN(f)) throw new EvalError('#VALUE!');
  return f;
}
const flat = (args) => args.flatMap((a) => (Array.isArray(a) ? a : [a]));
const numbers = (args) => flat(args).filter(isNum);  // in ranges, aggregates skip blanks, text and booleans

function round(x, n = 0) {  // half away from zero, like Excel (and Python's Decimal ROUND_HALF_UP)
  const d = Math.trunc(num(n)), f = 10 ** d, v = num(x);
  return Math.sign(v) * Math.round(Math.abs(v) * f + 1e-9) / f;
}
function criterion(crit) {
  const m = typeof crit === 'string' ? /^(<=|>=|<>|<|>|=)?(.*)$/.exec(crit) : null;
  const op = m ? (m[1] || '=') : '=';
  const raw = m ? m[2] : crit;
  const target = raw !== '' && !Number.isNaN(Number(raw)) ? Number(raw) : raw;
  const ops = { '=': (a, b) => a === b, '<>': (a, b) => a !== b, '<': (a, b) => a < b, '>': (a, b) => a > b, '<=': (a, b) => a <= b, '>=': (a, b) => a >= b };
  return (v) => {
    if (isNum(target)) { const f = Number(v); return v !== null && v !== '' && !Number.isNaN(f) && ops[op](f, target); }
    return ops[op](v, target);
  };
}
const FUNCS = {
  SUM: (...a) => numbers(a).reduce((s, x) => s + x, 0),
  MIN: (...a) => { const n = numbers(a); return n.length ? Math.min(...n) : 0; },
  MAX: (...a) => { const n = numbers(a); return n.length ? Math.max(...n) : 0; },
  AVERAGE: (...a) => { const n = numbers(a); if (!n.length) throw new EvalError('#DIV/0!'); return n.reduce((s, x) => s + x, 0) / n.length; },
  COUNT: (...a) => numbers(a).length,
  ABS: (x) => Math.abs(num(x)),
  ROUND: round,
  SUMIF: (rng, crit, sumRng) => { const test = criterion(crit); const s = sumRng ?? rng; return rng.reduce((t, v, i) => t + (test(v) ? num(s[i]) : 0), 0); },
};

class Parser {  // Excel precedence, low → high: comparison, &, + -, * /, ^, %, unary -
  constructor(toks, sheet, sheets, get) { Object.assign(this, { t: toks, i: 0, sheet, sheets, get }); }
  peek() { return this.t[this.i] || [null, null]; }
  take(value) { const tok = this.peek(); if (value !== undefined && tok[1] !== value) throw new Unsupported(`expected ${value}`); this.i += 1; return tok; }
  parse() { const v = this.comparison(); if (this.i !== this.t.length) throw new Unsupported(`unexpected ${this.peek()[1]}`); return v; }
  comparison() {
    let left = this.concat();
    while (['=', '<>', '<', '>', '<=', '>='].includes(this.peek()[1])) {
      const op = this.take()[1];
      const right = this.concat();
      const [a, b] = typeof left === 'string' || typeof right === 'string' ? [left, right] : [num(left), num(right)];
      left = { '=': a === b, '<>': a !== b, '<': a < b, '>': a > b, '<=': a <= b, '>=': a >= b }[op];
    }
    return left;
  }
  concat() {
    let left = this.additive();
    while (this.peek()[1] === '&') { this.take(); const right = this.additive(); left = `${left ?? ''}${right ?? ''}`; }
    return left;
  }
  additive() {
    let left = this.term();
    while (['+', '-'].includes(this.peek()[1])) { const op = this.take()[1]; const right = this.term(); left = op === '+' ? num(left) + num(right) : num(left) - num(right); }
    return left;
  }
  term() {
    let left = this.power();
    while (['*', '/'].includes(this.peek()[1])) {
      const op = this.take()[1];
      const right = this.power();
      if (op === '*') left = num(left) * num(right);
      else { if (num(right) === 0) throw new EvalError('#DIV/0!'); left = num(left) / num(right); }
    }
    return left;
  }
  power() { let left = this.percent(); while (this.peek()[1] === '^') { this.take(); left = num(left) ** num(this.percent()); } return left; }
  percent() { let v = this.unary(); while (this.peek()[1] === '%') { this.take(); v = num(v) / 100; } return v; }
  unary() {
    if (['-', '+'].includes(this.peek()[1])) { const op = this.take()[1]; const v = num(this.unary()); return op === '-' ? -v : v; }
    return this.atom();
  }
  atom() {
    const [kind, val] = this.take();
    if (kind === 'num') return Number(val);
    if (kind === 'str') return val.slice(1, -1).replaceAll('""', '"');
    if (kind === 'bool') return val === 'TRUE';
    if (kind === 'ref') return this.ref(val);
    if (kind === 'func') {
      const args = [];
      if (this.peek()[1] !== ')') {
        args.push(this.comparison());
        while (this.peek()[1] === ',') { this.take(); args.push(this.comparison()); }
      }
      this.take(')');
      if (val === 'IF') {
        const [cond, yes = true, no = false] = args;
        return (typeof cond === 'string' ? Boolean(cond) : num(cond)) ? yes : no;
      }
      if (!FUNCS[val]) throw new Unsupported(`function ${val}`);
      return FUNCS[val](...args);
    }
    if (val === '(') { const v = this.comparison(); this.take(')'); return v; }
    throw new Unsupported(`unexpected ${val}`);
  }
  ref(text) {
    let sheet = this.sheet;
    if (text.includes('!')) {
      const i = text.lastIndexOf('!');
      sheet = text.slice(0, i).replace(/^'|'$/g, '');
      text = text.slice(i + 1);
      if (!this.sheets.has(sheet)) throw new Unsupported(`external reference ${sheet}!${text}`);
    }
    text = text.replaceAll('$', '');
    if (!text.includes(':')) return this.get(sheet, text);
    const [a, b] = text.split(':');
    const ca = colToNum(/[A-Z]+/.exec(a)[0]), ra = Number(/\d+/.exec(a)[0]);
    const cb = colToNum(/[A-Z]+/.exec(b)[0]), rb = Number(/\d+/.exec(b)[0]);
    const out = [];
    for (let c = Math.min(ca, cb); c <= Math.max(ca, cb); c++) {
      for (let r = Math.min(ra, rb); r <= Math.max(ra, rb); r++) out.push(this.get(sheet, `${numToCol(c)}${r}`));
    }
    return out;
  }
}

export function evaluate(formula, sheet, get, sheets) {
  return new Parser(tokens(formula), sheet, sheets, get).parse();
}

// A what-if: set one cell to a value, recompute everything downstream in dependency order, keep nothing.
// cells: Map key -> {sheet, formula, num, text}; edges: [{a, b}] among `scope` (the cell and all it feeds).
export function preview({ key, value, scope, edges, cells, sheetOf, keyOf, sheets }) {
  const values = new Map([...cells].map(([k, c]) => [k, c.num ?? null]));  // numbers only, as in recalc.py
  const inbound = new Map(scope.map((k) => [k, new Set()]));
  const outbound = new Map(scope.map((k) => [k, new Set()]));
  const inScope = new Set(scope);
  for (const { a, b } of edges) { inbound.get(b)?.add(a); if (inScope.has(a)) outbound.get(a)?.add(b); }
  const order = [], seen = new Set();
  const ready = scope.filter((k) => ![...inbound.get(k)].some((x) => inScope.has(x)));
  while (ready.length) {
    const k = ready.pop();
    if (seen.has(k)) continue;
    seen.add(k); order.push(k);
    for (const nxt of outbound.get(k)) if ([...inbound.get(nxt)].every((x) => !inScope.has(x) || seen.has(x))) ready.push(nxt);
  }
  const tainted = new Set();
  for (const k of order) {
    const c = cells.get(k);
    if (k === key) { values.set(k, Number(value)); continue; }
    if (!c?.formula) continue;
    if ([...inbound.get(k)].some((x) => tainted.has(x))) { tainted.add(k); continue; }
    try {
      const v = evaluate(c.formula, sheetOf(k), (s, a) => values.get(keyOf(s, a)) ?? null, sheets);
      if (isNum(v)) values.set(k, v);
    } catch (e) {
      if (e instanceof Unsupported || e instanceof EvalError) tainted.add(k); else throw e;
    }
  }
  return { values, tainted, order };
}
