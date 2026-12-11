// node tests/cdp.mjs <url> <js-expression> [seconds] [profile-dir]: open the page in headless Chrome over the DevTools protocol and poll the expression until it is truthy; print it. For pages that need real time (a model loading, a worker opening storage), which --dump-dom does not wait for.
import { spawn } from 'child_process';
const [url, expr, secs = '90', profile = `/tmp/cdp-${process.pid}`] = process.argv.slice(2);
const port = 9300 + (process.pid % 500);
const chrome = spawn(process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ['--headless=new', '--disable-gpu', `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, ...(process.env.CI ? ['--no-sandbox'] : []), ...(process.env.EXTRA_CHROME_ARGS ? JSON.parse(process.env.EXTRA_CHROME_ARGS) : []), 'about:blank'], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 50; i++) { try { targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); break; } catch { await sleep(200); } }
const page = targets.find((t) => t.type === 'page');
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
ws.addEventListener('message', (m) => { const d = JSON.parse(m.data); if (pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } });
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await send('Page.navigate', { url });
let out = '';
for (let t = 0; t < Number(secs); t++) {
  await sleep(1000);
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true });
  out = r.result?.result?.value;
  if (out) break;
}
console.log(typeof out === 'string' ? out : JSON.stringify(out));
ws.close(); chrome.kill();
