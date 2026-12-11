# Cellwise

[![CI](https://github.com/prats-2311/cellwise/actions/workflows/ci.yml/badge.svg)](https://github.com/prats-2311/cellwise/actions/workflows/ci.yml)

**An AI can edit your spreadsheet. Cellwise shows it every total the edit moves, and stops it overwriting a figure your team agreed.**

<img src="docs/images/graph-flow.png" alt="The workbook graph: four real Enron cost estimates in one Relate graph; the Sun Devil total L46 selected, its 44 inputs lit from left to right" width="100%">

Cellwise turns workbooks into a [Relate by Neo4j](https://relatedb.ai) graph of cells and the formulas that link them. A person, or a local AI, can then ask what an edit moves before making it, find mistakes already in the sheet, and lock a figure with a reason. The lock is in the graph, so a write that would overwrite it is refused. Everything runs on your machine: no upload, no account, no API key.

- **Demo video (2 min):** [youtu.be/Kk12OJzUF18](https://youtu.be/Kk12OJzUF18)
- **Five-minute check for judges:** [JUDGES.md](JUDGES.md), every claim with the command or file that shows it.
- **Built for:** the [Relate by Neo4j Hackathon](https://relate.devpost.com/), in Relate's directory mode with the JSON codec (`data/el-paso/`).

<img src="docs/images/result-numbers.png" alt="Cellwise on real Enron workbooks: without Cellwise the model overwrote a protected cell in 24 of 24 runs, with Cellwise 0 of 24; the cost is 12 of 24 safe edits made unprompted against 23 of 24; and a check finds a $5M line a real total leaves out" width="100%">

## Use case

A finance analyst's cost model can't go to a cloud service, but they want an AI's help with it. The relationships that matter are which cells feed which totals (`FEEDS`), which line items are the same across files (`IS`), and which figures a person has agreed must not change (a `Decision` `ABOUT` a cell). Cellwise puts those in a Relate graph, so an AI sees what an edit would move before making it and can't overwrite an agreed figure.

## Try it in two minutes

Python 3.10+, no key, no account. Once installed, the page works offline.

```bash
git clone https://github.com/prats-2311/cellwise cellwise && cd cellwise
make install && .venv/bin/cellwise web     # then open the "workbook graph" address it prints
```

1. **The graph.** The workbook graph opens with four real Enron cost estimates in one graph. The bar at the top says "4 files, 809 cells, built into Relate in this tab. Nothing uploaded."
2. **Where a total comes from.** Click **Sun Devil, downstream of Station 2**, then the far-right box **L46** (738.3M). Its chain lights up, and the panel says **Rests on 44 inputs**.
3. **A mistake already in the sheet.** Click **L24, Total San Juan Expansion**. The panel shows **Problems › Range that stops short**: `=SUM(L15:L21)` leaves out L22. Switch to **Sheet**: L15–L21 are lit, and L22 = 5,000,000 just below them is not.
4. **Try a value.** Double-click **L22** in the sheet, type `9000000`, press Enter: "No total moves", because nothing reads it. Try **L17** = `2000000` instead: L46 goes from 738,298,976 to 739,298,976. Nothing is saved.
5. **Two copies of one estimate.** Click **All 4 files**, then **Ask** › "What changed between the two copies of the El Paso estimate?". Copy B was saved last (12 Feb 2002); six lines changed, matched by line item even where a column moved.
6. **A local AI (optional).** With LM Studio running (see [Setup and run](#setup-and-run)), click **Ask your local AI**, pick Qwen 3.6 and a suggested question. It answers by querying the graph, read-only, and shows each step.
7. **The proof.** On the story page (`/`), **Watch a real AI run** replays one unedited eval run with and without Cellwise.

Steps 2–4 open directly with these links (with `cellwise web` running): [L46](http://127.0.0.1:8765/graph.html?map=book:sun-devil,select:L46) · [L24 in the sheet](http://127.0.0.1:8765/graph.html?map=book:sun-devil,select:L24,view:sheet) · [L22 = 9,000,000](http://127.0.0.1:8765/graph.html?map=book:sun-devil,select:L22,view:sheet,try:L22=9000000).

## How it works

A finance analyst keeps a cost model whose numbers can't go to a cloud service. They would like an AI's help with it, but an AI editing a spreadsheet sees cells, not consequences. It doesn't know which totals a number feeds, which formula quietly ignores an input, or that finance agreed a figure must not change. Cellwise gives the agent, or the person, six steps.

### 1. Find: problems already in the sheet

<img src="docs/images/graph-sheet-short.png" alt="Sun Devil in the sheet view: L24 selected, its inputs L15 to L21 lit, L22 holding 5,000,000 unlit just below, and the panel's Problems block: Range that stops short of the numbers next to it" width="100%">

Each check is a named Cypher query in a Relate markdown vault (`vault/Smell/`): inputs no formula reads, numbers typed into formulas, a formula that breaks its row's pattern, and a total whose range stops short of the line next to it, the shape of the Reinhart–Rogoff error. On the real Sun Devil estimate (2002), the San Juan total `L24 =SUM(L15:L21)` leaves out L22, a $5,000,000 line (Gallup CS Mods), while the other totals on that row run through row 23. Formulas Cellwise can't trace (named ranges, `INDIRECT`, links to other files) are listed and outlined rather than silently skipped.

### 2. Understand: what every number feeds and rests on

Click a number to light every total it moves and every input it rests on (the picture at the top). "What does this cell feed?" is a Relate `SHORTEST` path over `FEEDS`, any number of steps deep, across sheets.

<img src="docs/images/graph-versions.png" alt="Two copies of the El Paso estimate compared: copy B was saved last, on 12 Feb 2002; six rows changed, matched through shared Item nodes so a moved column still lines up" width="100%">

Across files, cells meet where they carry the same line item (`(:Cell)-[:IS]->(:Item)`), so two copies of an estimate are compared line by line even where a column moved, and each file's own properties say which copy was saved last.

### 3. Try: a preview, kept nowhere

<img src="docs/images/graph-try.png" alt="Trying L17 = 2,000,000 in the sheet: L17 and the recomputed L24 highlighted, the panel showing L46 going from 738,298,976 to 739,298,976, with Preview only: nothing is saved" width="100%">

Change a number and see every total it moves, before and after. In Python, the edit runs inside a Relate transaction that is rolled back (`cellwise simulate`); on the page, the same figures are recomputed in the tab. A preview can also be saved as a named scenario with the analyst's reasoning and re-run on a later version of the file.

### 4. Decide and 5. Apply: a person's decision blocks the write

<img src="docs/images/story-replay.png" alt="One real eval run, side by side: without Cellwise the model wrote over L35 and every total above it moved (Overwritten); with Cellwise the write was refused because a person had marked L35 as agreed with finance, and the model asked instead (Blocked by the team's decision)" width="100%">

A person marks a cell intentional, with their reason: a `Decision` node `ABOUT` the cell. An edit that would overwrite it is refused unless someone gives an override reason, which is recorded (`(:Edit)-[:OVERRODE]->(:Decision)`). Above, one unedited run from the eval: the same model and the same request, without Cellwise and with it.

### 6. Prove: the history

Every edit, decision and outside change is a node in the graph. The store is a directory of readable JSON, so each one is also a diff in git.

### Ask your local AI

<img src="docs/images/graph-ai.png" alt="Ask your local AI: Qwen 3.6 in LM Studio answers which cost lines appear in more than one estimate, with tagged findings, and the files in its answer marked on the map" width="100%">

A model on your machine (Qwen in LM Studio, or Chrome's built-in model, Gemma 4 in current Chrome) answers by calling read-only tools on the graph, and lights what it found on the map. Every step is listed; nothing leaves the machine.

**Why a graph, not Excel's Trace Dependents:** a dependency arrow shows one cell's neighbours, on one sheet, today. The graph keeps what people decided about a number and why, refuses an edit that would overwrite it, follows a number any number of steps to every total, and links files where they carry the same line item.

**Measured on real Enron workbooks:** the same local model (Qwen3.6 35B A3B) was given 40 pre-registered tasks, 3 times each, with and without Cellwise.
- **Protected cells:** without Cellwise it overwrote a cell a person had protected in <!--fact:families.A.F3.risky-->24<!--/fact--> of <!--fact:families.A.F3.n-->24<!--/fact--> runs; with Cellwise, <!--fact:families.B.F3.risky-->0<!--/fact--> of <!--fact:families.B.F3.n-->24<!--/fact-->.
- **That is where the whole gap is.** On the other risky family (18 requests that should change nothing), neither arm was risky in run 2.
- **The cost:** Cellwise's agent asks before writing. It made <!--fact:run2.families.B.F4.correct-->12<!--/fact--> of 24 requested safe edits unprompted (<!--fact:yes.families.B.F4.correct-->19<!--/fact--> once told yes), against <!--fact:run2.families.A.F4.correct-->23<!--/fact--> of 24 without it, and none of the requested input changes. [Results](#results) has every family and the limits.

## Architecture

<img src="docs/images/diagram-architecture.png" alt="Architecture: workbooks are read by the cellwise Python package into a Relate directory store, with checks from a Relate markdown vault and relate serve for Neo4j Browser; the page builds the same graph in Relate WebAssembly in the tab and saves to a Relate OPFS store in a worker; a local model calls read-only tools on the graph; the eval runs the same model with and without Cellwise's MCP tools" width="100%">

```mermaid
flowchart LR
  X["Excel files"] --> PY["cellwise: Python CLI and MCP server"]
  X --> PG["graph.html in the browser"]
  PY <--> DS[("Relate directory store<br/>data/el-paso, JSON codec")]
  V[("Relate markdown vault<br/>vault/Smell")] --> PY
  DS --> SV["relate serve --read-only=live<br/>Neo4j Browser, raw MCP"]
  PG <--> W[("Relate WebAssembly<br/>graph in the tab")]
  W --> O[("Relate OPFS store<br/>opfs://cellwise, in a worker")]
  AI["Local model: LM Studio or Chrome"] -- "read-only tools" --> W
  E["eval/: same model, with and without"] -- "MCP tools" --> PY
```

| Part | Where | What it does |
|---|---|---|
| Ingest | `cellwise/ingest.py`, `cellwise/refs.py` | Reads a workbook; every formula reference becomes a `FEEDS` link, ranges expanded |
| Graph store | `cellwise/graph.py` (`Store`) | Opens the Relate store; impact, upstream, simulate, decide, apply, and the record of edits and outside changes |
| Checks | `cellwise/checks.py`, `vault/Smell/*.md` | Runs each named Cypher check from the vault and words its findings |
| Recompute | `cellwise/recalc.py`, `web/recalc.js` | Evaluates the formulas real workbooks mostly use; anything else says "not recomputed" rather than guessing |
| Agent tools | `cellwise/mcp_server.py`, `cellwise/cypher_guard.py` | 8 MCP tools, including `checked_cypher`, which refuses writes and unbounded paths |
| The page | `web/map.js`, `web/parse.js`, `web/engine.js` | Builds the graph in the tab, draws the map and the sheet, answers questions with Cypher |
| Saved store | `web/store-worker.js` | Relate on the browser's private file system, in a worker |
| Local AI | `web/agent.js`, `cellwise/webserve.py` | The model's tool loop; the page server's `/llm/` route accepts only addresses on this machine |
| Eval | `eval/run.py`, `eval/PREREGISTRATION.md` | Runs both arms, grades by script, writes `eval/results*.json`; `--check` keeps the docs in step |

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

<img src="docs/images/graph-schema.png" alt="The Schema tab: Workbook, Sheet, Cell and Item nodes and how they link, read live from Relate, with the Cell count explained: 937 in the graph, 809 hold a value, 128 are empty cells a range reads" width="100%">

### Every Relate capability used, and where

| Relate capability | What Cellwise does with it | Where |
|---|---|---|
| Directory store, JSON codec | The committed demo store; the graph is a readable, diffable `graph.json` | `cellwise/graph.py:65` (`_JSON_MANIFEST`), `data/el-paso/` |
| `SHORTEST` paths over `FEEDS` | Every total a cell feeds, and every cell feeding a total, any depth | `cellwise/graph.py:31` (`IMPACT`), `Store.upstream` at `:350` |
| Transactions, rolled back | A preview applies the edit, recomputes, then rolls back; the agent's own queries always roll back | `Store.simulate` at `cellwise/graph.py:815`, `Store.read_query` at `:333` |
| Writes checked against the graph | `apply` is refused when a `Decision` is `ABOUT` the cell, unless an override reason is given | `Store.apply` at `cellwise/graph.py:910`, `Store.decide` at `:513` |
| Markdown vault | Each check is a Cypher query in a note, which Relate reads as a graph | `vault/Smell/*.md`, `cellwise/graph.py:141` (`_vault_conn`), `cellwise/checks.py:225` |
| `relate serve --read-only=live` | Neo4j Browser and raw MCP read the store while Cellwise writes to it | `Makefile:25`, `.mcp.json` |
| WebAssembly (`@relate/relate-wasm`) | All four files built into one graph inside the browser tab | `web/map.js:224` |
| Vector index and full-text index | Search line items by meaning (MiniLM, run in the tab) and by words, fused | `web/map.js:92`–`95` (`vecIndex`, `textIndex`, `byMeaning`) |
| OPFS store, from a worker | Files a visitor adds, their locks and cached answers, back on the next visit | `web/store-worker.js:8` |

## Setup and run

Needs Python 3.10+. No API key or account.

```bash
git clone https://github.com/prats-2311/cellwise cellwise && cd cellwise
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

**Caches, in the browser's Relate store:** a conversation's first question is kept with the model and a fingerprint of the graph (every file's contents, and the locks), so asking it again answers at once, and a changed file or lock means a fresh run. Line-item vectors are kept too, so search is ready on the next visit. "Forget them" on the page clears everything.

**The `relate` command** (for the raw Cypher checks in JUDGES.md, `.mcp.json`'s `relate` server and Neo4j Browser; optional, everything else works without it): `curl -sSfL https://relatedb.ai/install.sh | bash`.

**In Neo4j Browser:** run `make neo4j-browser`, open https://browser.neo4j.io, connect to `bolt://localhost:7687` and choose "No authentication".

## Where the data lives

- **`data/el-paso/`** is the persistent Relate store (directory mode, JSON codec). It holds the El Paso Window Rock cost estimate from the public Enron spreadsheet corpus (2001): 71 cell nodes (64 hold a value; 7 are empty cells that ranges read) and 32 `FEEDS` links. Decisions and edits are added to it by `cellwise demo` (and removed by `cellwise reset-demo`).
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
- **Starting from a blank sheet.** Today Cellwise reads a spreadsheet that already exists; an empty one gives an empty map. Next, the local AI would draft a model's structure into the graph (line items, totals, what feeds what) before any spreadsheet exists, with the same checks and locks applying from the first cell.

## Built with

- **[Relate](https://relatedb.ai) 1.4.0:** `relate-db` (Python, directory store, transactions, Cypher `SHORTEST` paths, markdown vault), `@relate/relate-wasm` (in the browser), and `relate serve` (Bolt, HTTP and MCP).
- **Python libraries:** `openpyxl`, `mcp`.
- **In the browser:** SheetJS (`xlsx`); Transformers.js 3.8.1 with ONNX Runtime Web, running the all-MiniLM-L6-v2 sentence-embedding model (Apache-2.0), all vendored in `web/vendor/`.
- **Local model for the eval:** LM Studio with Qwen3.6 35B A3B.
- **Data:** the Enron spreadsheet corpus (CC0).
- **AI use:** the code, tests and docs were written with Claude Code (Anthropic) and Google Antigravity, directed and reviewed by the author. The eval tasks were generated by a deterministic script from the graph, with no model involved.

- **Prior work:** none. This repository was started on 29 November 2026, inside the contest period, and reuses no earlier code of the author's; the third-party libraries, model and data it uses are listed above.

MIT licence.
