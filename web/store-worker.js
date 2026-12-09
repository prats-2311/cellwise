// The map's saved graph: a Relate store in the browser's private file system (OPFS), which Relate can
// only open from a dedicated worker. The page sends Cypher; this worker runs it, one statement at a time.
import init, { RelateDb } from './vendor/relate-wasm/relate.js';

let ready = null;
async function open() {
  await init();
  return RelateDb.open('opfs://cellwise');
}

self.onmessage = async (e) => {
  const { id, q, p } = e.data;
  try {
    ready ||= open();
    const db = await ready;
    if (!q) { self.postMessage({ id, rows: [] }); return; }
    const res = JSON.parse(db.execute(q, p ? JSON.stringify(p) : null));
    self.postMessage({ id, rows: res.rows || [], error: res.error ? (typeof res.error === 'string' ? res.error : JSON.stringify(res.error)) : null });
  } catch (err) {
    self.postMessage({ id, error: String(err?.message || err), fatal: true });
  }
};
