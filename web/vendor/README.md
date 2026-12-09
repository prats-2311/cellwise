# Vendored files

Copied unchanged into the repo so the page works with no network at all: the workbook graph is built
by Relate in the browser tab, line items are embedded by a model running in the tab, and nothing is
fetched from anywhere.

| Path | Source | Version | Licence | sha256 |
|---|---|---|---|---|
| `relate-wasm/` (relate.js, relate_bg.wasm, trap.js, opfs.js, snippets/) | npm `@relate/relate-wasm` via cdn.jsdelivr.net | 1.4.0 | Apache-2.0 (its `package.json`) | relate.js `06063a66…`, relate_bg.wasm `ea632279…` |
| `transformers/` (transformers.min.js, ort-wasm-simd-threaded.jsep.mjs/.wasm) | npm `@huggingface/transformers` (its `dist/`, which bundles ONNX Runtime Web's WebAssembly build) | 3.8.1 | Apache-2.0 (`transformers/LICENSE`) | transformers.min.js `aa5002b7…`, the .wasm `c46655e8…` |
| `models/Xenova/all-MiniLM-L6-v2/` (config, tokenizer, onnx/model_quantized.onnx) | huggingface.co/Xenova/all-MiniLM-L6-v2, the ONNX export of sentence-transformers/all-MiniLM-L6-v2 | main, 2026-12-09 | Apache-2.0 (model card) | model_quantized.onnx `afdb6f1a…`, tokenizer.json `da0e7993…` |
| `xlsx.mjs` | npm `xlsx` (SheetJS) via cdn.jsdelivr.net | 0.18.5 | Apache-2.0 (`xlsx.LICENSE`) | `992eec8c…` |
| `fonts/schibsted-grotesk-latin-var.woff2` | Google Fonts, Schibsted Grotesk v7, Latin subset, variable 400–800 | v7 | SIL Open Font License 1.1 | `e3b56e90…` |
| `fonts/ibm-plex-mono-latin-{400,500}.woff2` | Google Fonts, IBM Plex Mono v23, Latin subset | v23 | SIL Open Font License 1.1 | `52de7009…`, `f17f5194…` |

Full hashes: `shasum -a 256` over these files; `tests/test_web.py` checks the page loads with every
outside host blocked.
