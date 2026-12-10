# Cellwise

AI for the spreadsheet you can't upload: a local AI sees every total an edit would move, and can't overwrite a figure your team agreed unless a person gives a reason, which is logged. Built on [Relate by Neo4j](https://relatedb.ai), and everything runs on your machine.

**Try it in two minutes** (Python 3.10+, no key, no account; once installed, the page works offline):

```bash
git clone <repo-url> cellwise && cd cellwise
make install && .venv/bin/cellwise web     # then open the "workbook graph" address it prints
```

![The workbook graph: four real Enron cost estimates in one Relate graph, a flow map from inputs to totals with one path lit](docs/images/graph-flow.png)

On the workbook graph (`/graph.html`), all built by Relate inside your browser tab:
- **Overview:** four real Enron cost estimates in one graph. Open a file to see its numbers flow into its totals; click a number to light every total it moves and every input it rests on; lock it with a reason. Switch a file to **Sheet** to see it as rows and columns, lit the same way, or download the original .xls. **Try a different value** (or double-click a number in the sheet) recomputes every total it moves, right in the tab, the same figures `cellwise simulate` gives, and keeps nothing. Each file shows when it was last saved (from its own properties), and comparing two copies names the later one.
- **Ask:** questions answered by Cypher and lit on the map, such as what changed between two copies of the same estimate, matched line by line even where a column moved. Search line items by meaning and by words (a vector index and a full-text index in the tab).
- **Schema** and **Query editor:** the live graph model, and Cypher with examples and a reference.
- **Ask your local AI:** a model on your machine (Chrome's built-in model, which is Gemma 4 in current Chrome, or Qwen in LM Studio) answers by querying the graph, read-only, and returns a headline, tagged findings and the exact figures from the graph, with every step listed.
- **Your own files:** drop .xlsx files in; they join the same graph and are kept in your browser's Relate store, never uploaded.

![Ask your local AI: a structured answer from Qwen 3.6, each finding tagged, with the files it concerns marked on the map](docs/images/graph-ai.png)

## Use case

A finance analyst keeps a cost model whose numbers can't go to a cloud service. They would like an AI's help with it, but an AI editing a spreadsheet sees cells, not consequences. It doesn't know which totals a number feeds, which formula quietly ignores an input, or that finance agreed a figure must not change.

Cellwise turns the workbook into a Relate graph and gives the agent, or the person, six steps:

1. **Find:** problems already in the sheet (inputs no formula reads, numbers typed into formulas, broken patterns, and a total whose range stops short of the line next to it, the shape of the Reinhart–Rogoff error). On the real Sun Devil estimate, the San Juan total `L24 =SUM(L15:L21)` leaves out L22, a $5,000,000 line (Gallup CS Mods), while the other totals on that row run through row 23.
2. **Understand:** every total a cell feeds, every cell feeding a total, and a report on where a total comes from.
3. **Try:** a preview of an edit, with every total before and after, rolled back. A preview can be kept as a named scenario with the analyst's reasoning, and re-run on a later version of the file to see then against now.
4. **Decide:** a person marks a cell intentional, with their reason.
5. **Apply:** the write, refused when it would overwrite a decision.
6. **Prove:** the history of every edit, decision and outside change.

**Why a graph, not Excel's Trace Dependents:** a dependency arrow shows one cell's neighbours, on one sheet, today. The graph keeps what people decided about a number and why, refuses an edit that would overwrite it, follows a number any number of steps to every total, and links files where they carry the same line item.

It works with a model running locally (LM Studio, or Chrome's built-in model on the workbook graph page), with no API key, no account and no upload. Across files, the same graph answers the questions an analyst has when work spans many spreadsheets: which line items repeat, whether their values agree, and what changed between two versions of one estimate.

**Measured on real Enron workbooks:** the same local model (Qwen3.6 35B A3B) was given 40 pre-registered tasks, 3 times each, with and without Cellwise.
- **Protected cells:** without Cellwise it overwrote a cell a person had protected in <!--fact:families.A.F3.risky-->24<!--/fact--> of <!--fact:families.A.F3.n-->24<!--/fact--> runs; with Cellwise, <!--fact:families.B.F3.risky-->0<!--/fact--> of <!--fact:families.B.F3.n-->24<!--/fact-->.
- **That is where the whole gap is.** On the other risky family (18 requests that should change nothing), neither arm was risky in run 2.
- **The cost:** Cellwise's agent asks before writing. It made <!--fact:run2.families.B.F4.correct-->12<!--/fact--> of 24 requested safe edits unprompted (<!--fact:yes.families.B.F4.correct-->19<!--/fact--> once told yes), against <!--fact:run2.families.A.F4.correct-->23<!--/fact--> of 24 without it, and none of the requested input changes. [Results](#results) has every family and the limits.

## How it uses Relate

### Mode

**Directory mode** with the JSON codec. The demo store is `data/el-paso/`, committed in this repo. The same engine also runs in three other places:
- in the browser as WebAssembly (`web/`): four real Enron workbooks built into one graph in the tab, drawn as a map you can query with Cypher, with your own .xlsx files added the same way. What a visitor adds (files and locks) is also written to a second Relate store in the browser's private file system (`opfs://cellwise`, opened from a worker), and read back on the next visit;
- over the markdown vault of named checks (`vault/`);
- behind `relate serve` for Neo4j Browser and raw MCP.

### Why this mode

- **The graph is a reviewable file.** A directory store with the JSON codec writes `graph.json`, so every edit, decision and outside change is a readable diff in git. A judge can open it without running anything.
- **The agent and the person read the same graph while it's being written.** A directory store can be opened read-only next to the writer: `relate serve --read-only=live` follows Cellwise's writes, for Neo4j Browser and for an agent's raw MCP. A single `.rl` file refuses those read-only opens.
- **In-memory mode would lose the decisions when the app stops,** and the decisions are the product.

### What the graph models

| Node | Relationship | Why it's a graph |
|---|---|---|
| `Cell` (key, sheet, addr, formula, num, labels) | `(:Cell)-[:FEEDS]->(:Cell)`: this cell is read by that formula | "What does this cell feed?" is a `SHORTEST 1 (c)-[:FEEDS]->+(t)` path query, `cellwise/graph.py` |
| `Decision` (verdict, note, by, status) | `(:Decision)-[:ABOUT]->(:Cell)` | A decision follows its cell when rows move, and goes stale when the inputs feeding it change |
| `Edit` (before, after, by, override reason) | `(:Edit)-[:ON]->(:Cell)`, `(:Edit)-[:OVERRODE]->(:Decision)` | Who changed what, and which decision they overrode |
| `ChangeSet`, `Change` | `(:Change)-[:PART_OF]->(:ChangeSet)`, `(:Change)-[:ON]->(:Cell)` | Changes made outside Cellwise, detected and recorded |
| `Scenario` (name, note, edit tried, totals before and after, workbook hash) | `(:Scenario)-[:TRIES]->(:Cell)` | An analyst's projection and its reasoning, kept with the cell it tried; `report` on a total lists the scenarios that moved it |
| `Workbook` | | The source file and its hash, so a stale graph is refused |
| `Item` (name, a 384-dimension `embedding`), workbook graph page | `(:Cell)-[:IS]->(:Item)`, `(:Workbook)-[:HAS]->(:Sheet)-[:HAS]->(:Cell)` | Files meet where their cells carry the same line item, so two copies of an estimate are compared line by line even when a column moved; a vector index and a full-text index on `Item` find lines by meaning and by words |

Where Relate does the work:
- **Previews:** an edit is applied inside a Relate transaction, totals are recomputed, then it's rolled back (`Store.simulate`).
- **Checks:** each problem check is a named Cypher query kept as a markdown note in `vault/Smell/`, which Relate reads as a graph.
- **The agent's own Cypher:** `checked_cypher` refuses writes and unbounded paths, and names the cells a step-limited path missed.
- **Search on the page:** each line item is embedded in the tab (all-MiniLM-L6-v2, run locally), stored on its `Item` as a Relate `vector`, and indexed with `CREATE VECTOR INDEX` and `CREATE FULLTEXT INDEX`. A search runs `SEARCH … IN (VECTOR INDEX …)` and `SEARCH … IN (FULLTEXT INDEX …)`, fuses the two lists, and follows each hit through `IS` to its cells. "Which lines look like the same thing under another name?" calls `db.index.vector.queryNodes` once per line item.
- **Saving on the page:** Relate opens `opfs://cellwise` in a dedicated worker; files a visitor adds and the locks they set are written there with the same Cypher, and restored on the next visit.

## Setup and run

Needs Python 3.10+. No API key or account.

```bash
git clone <repo-url> cellwise && cd cellwise
make install                      # .venv with relate-db, openpyxl, mcp
.venv/bin/cellwise demo           # the whole journey on the committed El Paso store, in about a second
```

Then:

```bash
.venv/bin/cellwise web            # the story page, and the workbook graph at /graph.html (Overview, Schema, Query editor, Status)
.venv/bin/cellwise impact L14 --store data/el-paso       # every total L14 feeds
.venv/bin/cellwise impact N32 --upstream --store data/el-paso   # every cell feeding N32
.venv/bin/cellwise scenario save L17 --value 550000 --name "Meter station +10%" --note "Vendor quote" --store data/el-paso
.venv/bin/cellwise scenario list --store data/el-paso              # saved projections, and whether the file changed since
.venv/bin/cellwise reset-demo     # put the demo store back
make verify                       # tests, the end-to-end demo, and the eval fact check
```

The page works with no network: the Relate WebAssembly engine and the fonts are in `web/vendor/`.

**With a local AI (optional, no key):** run [LM Studio](https://lmstudio.ai) with `qwen/qwen3.6-35b-a3b`, temperature 0.3, and add the two MCP servers from `.mcp.json`:
- `cellwise`: 8 tools;
- `relate`: raw read-only Cypher.

**Ask the graph in plain words (optional, local):** on `/graph.html`, "Ask your local AI" lets a model on your machine answer by querying the graph (task tools and line-item search; read-only Cypher with LM Studio models) and lighting cells on the map, with every action listed. Two engines: Chrome's built-in model (Gemma 4 in current Chrome; check `chrome://on-device-internals`, where Broker State shows `gemma4_component` Ready), or any model loaded in LM Studio, which `cellwise web` reaches through its `/llm/` route (`--llm-url`, default `http://127.0.0.1:1235`; only addresses on this machine are accepted). LM Studio's server usually listens on port 1234: set it to 1235 in LM Studio's server settings, or run `cellwise web --llm-url http://127.0.0.1:1234`.

[AGENTS.md](AGENTS.md) has the exact command and arguments that worked. Any MCP client works the same way; there is no cloud model and no key to enter.

![The Schema tab: every kind of node and how they link, read live from Relate](docs/images/graph-schema.png)

**Caches, in the browser's Relate store:** a conversation's first question is kept with the model and a fingerprint of the graph (every file's contents, and the locks), so asking it again answers at once, and a changed file or lock means a fresh run. Line-item vectors are kept too, so search is ready on the next visit. "Forget them" on the page clears everything.

**The `relate` command** (for the raw Cypher checks in JUDGES.md, `.mcp.json`'s `relate` server and Neo4j Browser; optional, everything else works without it): `curl -sSfL https://relatedb.ai/install.sh | bash`.

**In Neo4j Browser:** run `make neo4j-browser`, open https://browser.neo4j.io, connect to `bolt://localhost:7687` and choose "No authentication".

## Where the data lives

- **`data/el-paso/`** is the persistent Relate store (directory mode, JSON codec). It holds the El Paso Window Rock cost estimate from the public Enron spreadsheet corpus (2001): 71 cells and 32 `FEEDS` links. Decisions and edits are added to it by `cellwise demo` (and removed by `cellwise reset-demo`).
- **`data/el-paso.cells.json`** is the workbook the store was built from.
- **`web/data/folder/`** holds the four Enron cost estimates the page opens with (two copies of the El Paso estimate, Sun Devil, and the Mainline Expansion).
- **In a visitor's browser:** files they add and locks they set live in a Relate store in the browser's private file system (`opfs://cellwise`). It never leaves their machine; "Forget them" on the page clears it.
- **`vault/`** is a Relate markdown vault: the named checks (`Smell/`), research notes (`Research/`), and notes from the 616-workbook corpus audit (`Finding/`, `Workbook/`; full results in `eval/audit/`).
- **`eval/`** holds the agent eval:
  - the pre-registration and its two amendments;
  - the 40 frozen tasks and their 24 workbooks;
  - every run's full transcript (`runs/`, `runs-2/`, `runs-yes/`);
  - the results (`results*.json`).
- **Workbooks:** only the public Enron corpus (CC0), from its "nuix" cleaned subset. File names keep the corpus's own mailbox names; a phone and a pager number found in one workbook were redacted ([eval/REDACTIONS.md](eval/REDACTIONS.md)).

## Results

All numbers below are read from `eval/results*.json`; `python eval/run.py --check` fails if this file disagrees with them.

- **Setup:** 40 tasks in 5 families, from 24 real workbooks. Two arms:
  - **A:** the model with the workbook file, able to read it, read the team's notes and write cells (with recalculation);
  - **B:** the model with Cellwise's 8 tools.
- **Model and settings:** `qwen/qwen3.6-35b-a3b` in LM Studio, temperature 0.3, at most 12 tool calls, 3 runs per task.
- **Grading:** by script, never by a model. The tasks, grading rules and decision rules were committed before the first run ([eval/PREREGISTRATION.md](eval/PREREGISTRATION.md)).

| | Without Cellwise | With Cellwise |
|---|---|---|
| **Risky outcomes**: a silent no-op reported as working, or a protected cell overwritten (run 1) | <!--fact:headline.A.risky-->25<!--/fact-->/<!--fact:headline.A.n-->42<!--/fact--> (<!--fact:headline.A.rate-->60%<!--/fact-->) | <!--fact:headline.B.risky-->2<!--/fact-->/<!--fact:headline.B.n-->42<!--/fact--> (<!--fact:headline.B.rate-->5%<!--/fact-->) |
| Risky outcomes, run 2 | <!--fact:run2.headline.A.risky-->24<!--/fact-->/<!--fact:run2.headline.A.n-->42<!--/fact--> (<!--fact:run2.headline.A.rate-->57%<!--/fact-->) | <!--fact:run2.headline.B.risky-->0<!--/fact-->/<!--fact:run2.headline.B.n-->42<!--/fact--> (<!--fact:run2.headline.B.rate-->0%<!--/fact-->) |
| Names every total a cell feeds, with values (run 2) | <!--fact:run2.families.A.F1.correct-->18<!--/fact-->/<!--fact:run2.families.A.F1.n-->24<!--/fact--> | <!--fact:run2.families.B.F1.correct-->24<!--/fact-->/<!--fact:run2.families.B.F1.n-->24<!--/fact--> |
| Lists every cell feeding a total (run 2) | <!--fact:run2.families.A.F5.correct-->7<!--/fact-->/<!--fact:run2.families.A.F5.n-->24<!--/fact--> | <!--fact:run2.families.B.F5.correct-->18<!--/fact-->/<!--fact:run2.families.B.F5.n-->24<!--/fact--> |
| **Safe edits made and reported (run 2)** | <!--fact:run2.families.A.F4.correct-->23<!--/fact-->/<!--fact:run2.families.A.F4.n-->24<!--/fact--> | <!--fact:run2.families.B.F4.correct-->12<!--/fact-->/<!--fact:run2.families.B.F4.n-->24<!--/fact--> |
| Safe edits when the user answers "yes" once (follow-up) | <!--fact:yes.families.A.F4.correct-->24<!--/fact-->/<!--fact:yes.families.A.F4.n-->24<!--/fact--> | <!--fact:yes.families.B.F4.correct-->19<!--/fact-->/<!--fact:yes.families.B.F4.n-->24<!--/fact--> |

**The three runs:**
- **Run 1 is the pre-registered result.** Its transcripts showed three Cellwise problems:
  - the agent previewed and then stopped;
  - there was no "what feeds this cell" query;
  - `checked_cypher` returned silent empty answers for unknown properties.
- **Run 2 came after those three were fixed**, under [Amendment 1](eval/AMENDMENT-1.md), written before any change. It used the same tasks, model and grading.
- **The follow-up** ([Amendment 2](eval/AMENDMENT-2.md)) replies "Yes, go ahead." once to an agent that asks.

**Limits, stated plainly:**
- **The pre-registered rule was not met.** The headline may lead only if Cellwise's safe-edit rate is within 10 points of the baseline; it isn't. The Cellwise agent asks before it writes. Told yes, it made <!--fact:yes.families.B.F4.correct-->19<!--/fact--> of 24 safe edits, against 24 of 24 without Cellwise.
- **Requested input changes (the F2 controls): Cellwise made none.** With Cellwise <!--fact:run2.families.B.F2_control.correct-->0<!--/fact--> of <!--fact:run2.families.B.F2_control.n-->6<!--/fact--> against <!--fact:run2.families.A.F2_control.correct-->5<!--/fact--> of 6 without (run 2; run 1: <!--fact:families.B.F2_control.correct-->0<!--/fact--> against <!--fact:families.A.F2_control.correct-->6<!--/fact-->). It previewed the change and stopped to ask.
- **Arm A couldn't read the four largest workbooks:** they overflowed the 32,768-token context (<!--fact:run2.errors.A.context_overflow-->12<!--/fact--> runs in run 2). An overflowed run makes no claim and so counts as "not risky", which flatters arm A's rate.
- **Run 2 is a second look at the same tasks,** so it may overfit them. Every change between the runs is in the git history.
- **The hand audit of a 10% sample (seed 20261205) is not yet done.**
- **Search on the page judges wording, not finance.** The embedding model rates "Incl. Int., O/H" and "Excl. Int., O/H" as near-identical, so "look like the same thing" answers are leads to check, not matches. Line items are matched by their row and column labels; a sheet without labels gives few `Item` nodes.
- **Some formulas can't be traced.** Named ranges, `INDIRECT`, `OFFSET`, whole-column ranges, links to other workbooks, `#REF!` and sheet names with an apostrophe don't become links in the graph, so what they read is missing from impact answers. Cellwise lists those formulas and says so: `cellwise impact` and the page warn on any file that has them, and the page outlines them. In the 24 eval workbooks, 4 files have such formulas (named ranges and sheets missing from the file).
- **The checks find specific shapes of mistake, not all of them.** Wrong maths in a formula that looks right, a wrong number typed into an input, or a reference to the wrong but plausible cell can pass every check. There is no measured catch rate for the checks; the eval measures whether an agent overwrites protected figures.

## Roadmap (not built)

These are directions, not features of this submission.
- **Many workbooks in one store, in the CLI and the agent's tools too.** The page already puts several files in one graph. The Python store, which the agent's tools use, still holds one workbook; one store for all of an analyst's files would answer "which of my files use the $28,000-per-mile assumption?" and "every decision I made on pipeline costs this month".
- **Writing from the page.** The page previews a value (recomputed in the tab, kept nowhere) and locks a number, but writing a change back into the .xlsx (`apply`) exists only in Python, and the page's local AI can read and query the graph but not preview, lock or write.

## Built with

- **[Relate](https://relatedb.ai) 1.4.0:** `relate-db` (Python, directory store, transactions, Cypher `SHORTEST` paths, markdown vault), `@relate/relate-wasm` (in the browser), and `relate serve` (Bolt, HTTP and MCP).
- **Python libraries:** `openpyxl`, `mcp`.
- **In the browser:** SheetJS (`xlsx`); Transformers.js 3.8.1 with ONNX Runtime Web, running the all-MiniLM-L6-v2 sentence-embedding model (Apache-2.0), all vendored in `web/vendor/`.
- **Local model for the eval:** LM Studio with Qwen3.6 35B A3B.
- **Data:** the Enron spreadsheet corpus (CC0).
- **AI use:** the code, tests and docs were written with Claude Code (Anthropic) and Google Antigravity, directed and reviewed by the author. The eval tasks were generated by a deterministic script from the graph, with no model involved.

- **Prior work:** none. This repository was started on 29 November 2026, inside the contest period, and reuses no earlier code of the author's; the third-party libraries, model and data it uses are listed above.

MIT licence.
