# AGENTS.md

## What Cellwise is

Before you change a number, see every total a spreadsheet cell feeds; people and AI agents preview edits inside rolled-back Relate transactions, record decisions on cells, and cannot silently overwrite what a person protected. Built on Relate by Neo4j.

## The journey

| Step | Purpose | CLI command | MCP tool |
|---|---|---|---|
| 1. Find | Spot ignored inputs, typed-in numbers, and pattern-breaking formulas | `problems` (`risks`), `audit`, `checks` (`smells`) | `problems` |
| 2. Understand | Trace every total a cell feeds, rank drivers, and explain provenance | `impact`, `drivers`, `report` | `impact`, `drivers`, `report` |
| 3. Try | Preview an edit inside a rolled-back Relate transaction; keep it as a named scenario with your reasoning, and re-run it on a later file | `simulate`, `scenario` | `simulate_edit` (`save_as`, `note`) |
| 4. Decide | Record a person's verdict (`intentional` or `accidental`) on a cell | `decide`, `decisions` | `decide` |
| 5. Apply | Write an edit to the workbook with backup, or stop on a protected cell | `apply` | `apply_edit` |
| 6. Prove | Inspect edit/change history and run checked read-only Cypher | `history`, `cypher` | `checked_cypher` |

## Run it

Install for development inside a clone:

```bash
make install
```

Or install as a standalone CLI tool:

```bash
pipx install git+https://github.com/prats-2311/cellwise
```

Run the built-in El Paso demo, check environment health, run the test suite + end-to-end demo script, launch the browser explorer (then open the printed URL), inspect the committed demo store (`data/el-paso`), and restore it:

```bash
cellwise demo
cellwise doctor
make verify
cellwise web
cellwise problems --store data/el-paso
cellwise impact L14 --store data/el-paso
cellwise drivers N32 --store data/el-paso
cellwise report --total N32 --store data/el-paso
cellwise simulate L29 --formula "L27*(1+I29)" --store data/el-paso
cellwise scenario save L17 --value 550000 --name "Meter station +10%" --note "Vendor quote came in higher" --store data/el-paso
cellwise scenario list --store data/el-paso
cellwise decisions --store data/el-paso
cellwise history --store data/el-paso
cellwise reset-demo
```

To build a store for your own workbook:

```bash
cellwise load <workbook> --store <dir>
```

## Agents (MCP)

`.mcp.json` starts two stdio MCP servers:

- `cellwise` (`.venv/bin/python -m cellwise mcp --store data/el-paso`): exposes the 8 journey tools (`problems`, `impact`, `drivers`, `report`, `simulate_edit`, `decide`, `apply_edit`, `checked_cypher`).
- `relate` (`relate serve --database data/el-paso --mcp stdio --read-only=live`): exposes Relate's own MCP server for raw read-only Cypher, following Cellwise's writes live.

Guardrails:

- `apply_edit` (and `cellwise apply`) is blocked when a cell has a current `intentional` decision (exit code 4, `blocked_by_decision`) unless `override_reason` is supplied with the person's agreement.
- The Claude Code `PreToolUse` hook (`.claude/settings.json` running `hooks/pre_edit.py`) blocks `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, and `Bash` commands that write directly to workbooks (`.xlsx`, `.xlsm`, `.xls`, `.cells.json`) or `data/el-paso/`, routing edits through `apply_edit` or `cellwise apply`.
- `checked_cypher` (and `cellwise cypher`) validates Cypher before executing inside a rolled-back transaction: it refuses writes and unbounded `FEEDS` paths without `SHORTEST`/`ANY`, and flags step-limited paths (such as `-[:FEEDS*0..5]->`) with a warning naming every cell missed beyond the bound.

## Run it fully local

Configure LM Studio (or any MCP client) with the two servers from `.mcp.json` (tested with Qwen3.6 35B A3B (MLX 4-bit), temperature 0.3; no API key is needed for anything except an optional cloud model):

```json
{
  "mcpServers": {
    "cellwise": {
      "command": ".venv/bin/python",
      "args": ["-m", "cellwise", "mcp", "--store", "data/el-paso"]
    },
    "relate": {
      "command": "relate",
      "args": ["serve", "--database", "data/el-paso", "--mcp", "stdio", "--read-only=live"]
    }
  }
}
```

In LM Studio's Custom MCP form, use absolute paths: put the program alone in **Command** (for example `/path/to/cellwise/.venv/bin/python`), enter each argument separately (`-m`, `cellwise`, `mcp`, `--store`, `/path/to/cellwise/data/el-paso`), and set the working directory to the repository. For `relate`, the Command is the full path of the `relate` binary, with the arguments `serve`, `--database`, `<store path>`, `--mcp`, `stdio` and `--read-only=live`.

Outside a repository checkout, create a local demo store with `cellwise reset-demo --store <dir>` and pass that store path (with `cellwise` as the command) to both servers.

## Explore the graph yourself

- **Neo4j Browser:** start the local server with `make neo4j-browser`, then open `https://browser.neo4j.io`, connect to `bolt://localhost:7687`, and choose "No authentication" (expected steps; connecting from `browser.neo4j.io` has not been verified via browser automation). Example queries:

  Everything feeding `N32` (the `SHORTEST 1` form):
  ```cypher
  MATCH p = SHORTEST 1 (c:Cell)-[:FEEDS]->+(t:Cell {key: "El Paso Window Rock Study!N32"})
  RETURN DISTINCT c.key AS cell, length(p) AS steps
  ORDER BY steps, cell
  ```

  Decisions with their cells:
  ```cypher
  MATCH (d:Decision)
  OPTIONAL MATCH (d)-[:ABOUT]->(c:Cell)
  RETURN d.id AS id, d.verdict AS verdict, d.status AS status, d.note AS note, c.key AS cell
  ORDER BY d.seq
  ```

  Problems found by one check (`hardcoded-on-path`):
  ```cypher
  MATCH (f:Cell)
  WHERE f.formula <> '' AND ANY(n IN f.lits WHERE n <> 0 AND n <> 1)
  RETURN f.key AS cell, [n IN f.lits WHERE n <> 0 AND n <> 1] AS typed_numbers
  ```

- **Raw Relate CLI** on the store:
  ```bash
  relate --database data/el-paso --read-only "MATCH (c:Cell) RETURN count(c) AS cells"
  ```

- **The vault:**
  ```bash
  relate --snapshot-format markdown --markdown-body-properties text --database vault
  ```

## How Relate is used, and why

- Directory store with the JSON codec, so the graph is diffable in git and readable alongside a writer (`data/el-paso/manifest.json`, `data/el-paso/graph.json`, `cellwise/graph.py`).
- `SHORTEST 1 …->+` path queries to trace downstream totals and upstream inputs without path explosion (`cellwise/graph.py`).
- Transactions with rollback (`conn.autocommit = False` … `conn.rollback()`) for `simulate` previews and `checked_cypher` (`cellwise/graph.py`, `cellwise/api.py`).
- WebAssembly (`@relate/relate-wasm@1.4.0`) in the browser to build the graph and run vault Cypher checks client-side (`web/app.js`, `web/index.html`).
- Markdown vault for named Cypher checks, research citations, and audited findings (`vault/Smell/*.md`, `vault/README.md`, `cellwise/graph.py`).

## Data model

- `:Cell`: `key`, `sheet`, `addr`, `row`, `col`, `formula`, `num`, `text`, `lits`, `row_label`, `col_label`, `sig`, `msig`.
- `(:Cell)-[:FEEDS]->(:Cell)`: cell-to-formula dataflow edge.
- `(:Decision)-[:ABOUT]->(:Cell)`: `:Decision` (`id`, `seq`, `verdict`, `note`, `by`, `at`, `anchor_key`, `anchor_sheet`, `anchor_row_label`, `anchor_col_label`, `anchor_sig`, `anchor_upstream`, `status`, `reason`, `changed_upstream_json`).
- `(:Edit)-[:ON]->(:Cell)` and `(:Edit)-[:OVERRODE]->(:Decision)`: `:Edit` (`id`, `seq`, `tseq`, `cell`, `by`, `at`, `override_reason`, `before_formula`, `before_value`, `after_formula`, `after_value`, `totals_json`).
- `:ChangeSet` (`id`, `tseq`, `at`, `by`, `sha_before`, `sha_after`, `cells_changed`, `cells_added`, `cells_removed`, `totals_json`, `truncated`), `(:Change)-[:PART_OF]->(:ChangeSet)`, and `(:Change)-[:ON]->(:Cell)` (`changeset`, `cell`, `before_formula`, `before_value`, `after_formula`, `after_value`).
- `:Workbook`: `name`, `source_sha256`, `sheets`, `built_at`, `input_path`, `input_sha256`.
- `(:Scenario)-[:TRIES]->(:Cell)`: `:Scenario` (`id`, `seq`, `name`, `note`, `by`, `at`, `cell`, `edit_value`, `edit_formula`, `totals_json`, `workbook_sha`), a saved preview; re-linked to its cell when the workbook reloads.
- In the vault (`vault/`): `:Smell` (`name`, `title`, `order`, `query`, `text`), `:Research` (`name`, `title`, `authors`, `venue`, `year`, `url`, `text`), `:Finding` (`name`, `kind`, `cell`, `label`, `detail`, `evidence_json`, `totals`, `review`, `review_note`), and `:Workbook` (`name`, `file`, `cells`, `feeds`, `status`, `text`).

## Exit codes and JSON

- `0`: ok
- `1`: runtime error (`runtime_error`, `bad_smell`)
- `2`: usage error or unknown cell (`usage`, `unknown_cell`, `no_graph`, `unsupported_input`, `unsafe_query`)
- `3`: stale graph refused (`stale_graph`)
- `4`: blocked by a decision (`blocked_by_decision`)

Every CLI command supports `--json`. Errors in JSON mode print `{"error": {"kind", "message", "exit_code"}}` (plus `"decision"` on exit code 4). JSON keys are stable identifiers (they keep their names across aliases, e.g. `risks` in `cellwise problems --json`).

## Where the evidence lives

- `eval/PREREGISTRATION.md`, `eval/AMENDMENT-1.md`, `eval/AMENDMENT-2.md`: the agent eval's rules, written before its runs.
- `eval/results.json` (run 1), `eval/results-2.json` (run 2), `eval/results-yes.json` (follow-up), and every transcript in `eval/runs*/`; `python eval/run.py --check` checks README.md and JUDGES.md against them.
- `eval/audit/results.json` and `eval/audit/summary.md`: corpus audit of 616 Enron workbooks.
- `vault/Finding/`: rare findings written by `cellwise audit --write-vault`.
- `tests/`: pytest suite covering graph queries, CLI, MCP, pre-edit hook, JS/Python parity, wheel install, and browser WebAssembly execution.
- `.github/workflows/ci.yml`: CI across Ubuntu, macOS, and Windows running `pytest -q` and `bash demo/run_demo.sh`.
