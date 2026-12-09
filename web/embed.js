// Sentence embeddings in this tab: all-MiniLM-L6-v2 (384 dimensions) through Transformers.js and ONNX
// Runtime's WebAssembly build, all vendored, so no text leaves the machine and it works offline.
const BASE = new URL('vendor/', import.meta.url).href;
export const DIMS = 384;

let pipe = null;
export async function loadEmbedder() {
  if (!pipe) {
    const T = await import(`${BASE}transformers/transformers.min.js`);
    T.env.allowRemoteModels = false;
    T.env.allowLocalModels = true;
    T.env.useBrowserCache = false;
    T.env.localModelPath = `${BASE}models/`;
    T.env.backends.onnx.wasm.wasmPaths = `${BASE}transformers/`;
    pipe = T.pipeline('feature-extraction', 'Xenova/all-MiniLM-L6-v2', { dtype: 'q8', device: 'wasm' });
  }
  const ex = await pipe;
  return async (texts) => {
    const out = [];
    for (let i = 0; i < texts.length; i += 64) {
      const t = await ex(texts.slice(i, i + 64), { pooling: 'mean', normalize: true });
      out.push(...t.tolist());
    }
    return out;
  };
}
