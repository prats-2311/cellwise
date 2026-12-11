// node tools/shoot.mjs <url> <out.png> [ready-expression] [setup-js] [width] [height]
// Screenshot a page in headless Chrome over the DevTools protocol: wait until ready-expression is truthy,
// run setup-js (scroll, open a panel), wait a moment, then capture (the window, or the element CLIP names). The README's screenshots come from this.
import { spawn } from 'child_process';
import { writeFileSync, mkdtempSync } from 'fs';
import { tmpdir } from 'os';
import { join } from 'path';

const [url, out, ready = 'true', setup = '', width = '1500', height = '900'] = process.argv.slice(2);
const port = 9800 + (process.pid % 150);
const chrome = spawn(process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ['--headless=new', '--disable-gpu', '--hide-scrollbars', `--remote-debugging-port=${port}`,
    `--user-data-dir=${mkdtempSync(join(tmpdir(), 'shoot-'))}`, `--window-size=${width},${height}`, 'about:blank'], { stdio: 'ignore' });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 50; i++) { try { targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json(); break; } catch { await sleep(200); } }
const ws = new WebSocket(targets.find((t) => t.type === 'page').webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r));
let id = 0; const pending = new Map();
ws.addEventListener('message', (m) => { const d = JSON.parse(m.data); if (pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } });
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const run = async (expression) => (await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result?.result?.value;

await send('Emulation.setDeviceMetricsOverride', { width: Number(width), height: Number(height), deviceScaleFactor: 1, mobile: false });
await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
await send('Page.navigate', { url });
let ok = false;
for (let t = 0; t < 120 && !ok; t++) { await sleep(1000); ok = Boolean(await run(ready)); }
if (!ok) { console.error(`not ready: ${ready}`); chrome.kill(); process.exit(1); }
if (setup) { await run(setup); }
await sleep(1500);
// CLIP=<css selector>: capture just that element, even where it runs past the window
const clip = process.env.CLIP ? await run(`(() => { const r = document.querySelector(${JSON.stringify(process.env.CLIP)}).getBoundingClientRect();
  return { x: r.left + scrollX, y: r.top + scrollY, width: r.width, height: r.height, scale: 1 }; })()`) : null;
const shot = await send('Page.captureScreenshot', { format: 'png', ...(clip ? { clip, captureBeyondViewport: true } : {}) });
writeFileSync(out, Buffer.from(shot.result.data, 'base64'));
console.log(out);
ws.close(); chrome.kill();
