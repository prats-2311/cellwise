# Vendored files

Copied unchanged into the repo so the page works with no network at all: the workbook graph is built
by Relate in the browser tab, and nothing is fetched from anywhere.

| Path | Source | Version | Licence | sha256 |
|---|---|---|---|---|
| `relate-wasm/` (relate.js, relate_bg.wasm, trap.js, opfs.js, snippets/) | npm `@relate/relate-wasm` via cdn.jsdelivr.net | 1.4.0 | Apache-2.0 (its `package.json`) | relate.js `06063a66…`, relate_bg.wasm `ea632279…` |
| `xlsx.mjs` | npm `xlsx` (SheetJS) via cdn.jsdelivr.net | 0.18.5 | Apache-2.0 (`xlsx.LICENSE`) | `992eec8c…` |
| `fonts/schibsted-grotesk-latin-var.woff2` | Google Fonts, Schibsted Grotesk v7, Latin subset, variable 400–800 | v7 | SIL Open Font License 1.1 | `e3b56e90…` |
| `fonts/ibm-plex-mono-latin-{400,500}.woff2` | Google Fonts, IBM Plex Mono v23, Latin subset | v23 | SIL Open Font License 1.1 | `52de7009…`, `f17f5194…` |

Full hashes: `shasum -a 256` over these files; `tests/test_web.py` checks the page loads with every
outside host blocked.
