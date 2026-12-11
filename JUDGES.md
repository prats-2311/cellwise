# Checking Cellwise in five minutes

Every claim below comes with the command or file that shows it. Nothing needs a key or an account.

## Run it

```bash
make install && .venv/bin/cellwise demo
.venv/bin/cellwise web           # open the "workbook graph" address it prints (/graph.html)
```

`/graph.html` is the workbook graph, a full-screen page with Overview, Schema, Query editor and Status tabs. It opens on a map: four real Enron cost estimates built into one Relate graph in your tab (`(:Workbook)-[:HAS]->(:Sheet)-[:HAS]->(:Cell)-[:FEEDS]->(:Cell)`, plus `(:Cell)-[:IS]->(:Item)` where files share a line item). Open a file to see its numbers flow into its totals, click one to light its path, lock it with a reason, or ask the graph a question; every answer shows its Cypher, which you can edit. Drop your own .xlsx files in the same way. Below it is a real eval run: the same local model, asked to change a figure finance had protected, with and without Cellwise. It all works with your network off.

## A five-minute path

| Step | Do | You should see | Relate behind it |
|---|---|---|---|
| 1 | `.venv/bin/cellwise demo` | Nine steps; at step 6 the agent's edit to L29 is refused, "a person marked L29 as intentional" (exit 4) | A `Decision` node `ABOUT` the cell, checked before the write |
| 2 | `.venv/bin/cellwise impact L14 --store data/el-paso` | L14 feeds 2 totals: L32 through L20 → L23 → L27 → L30, and N32 through L20 → L23 → L27 → L29 | A `SHORTEST` path over `FEEDS` |
| 3 | `.venv/bin/cellwise web`, open the "workbook graph" address, click **Sun Devil**, then the total **L46** | The chain into the $738,298,976 total lit in green, 44 inputs listed | Relate in the browser (WebAssembly): `FEEDS*1..30` both ways |
| 4 | Click **L24**, switch to **Sheet**, double-click **L22**, type `9000000`, press Enter | Problems › "Range that stops short": `=SUM(L15:L21)` leaves out L22 ($5,000,000); the preview says "No total moves" | A vault check (`vault/Smell/range-stops-short.md`) over `FEEDS`; the preview recomputes downstream in the tab and keeps nothing |
| 5 | **All 4 files** › **Ask** › "What changed between the two copies of the El Paso estimate?" | Copy B was saved last (12 Feb 2002); six changes: five lines moved from column P to R, and the pressure range changed from 800–900 to 775–875 psig | `Item` nodes shared by both files: matched by line item, not by address |
| 6 | Lock any number with a reason, reload the page | The lock is still there; on the Status tab, "Saved store: On" | A second Relate store in the browser's private file system (OPFS) |

Then `.venv/bin/cellwise reset-demo` puts the demo store back; `git status` is clean afterwards.

## Claims and where to check them

The checks that start with `relate` need the Relate command: `curl -sSfL https://relatedb.ai/install.sh | bash`. The rest need only `make install`.

| Claim | Check |
|---|---|
| The store is persistent and committed: directory mode, JSON codec | `data/el-paso/` (a readable `graph.json`), `relate --database data/el-paso --read-only "MATCH (c:Cell) RETURN count(c) AS cells"` |
| "What does this cell feed" is a Relate path query | `.venv/bin/cellwise impact L14 --store data/el-paso`; the Cypher is `IMPACT` in `cellwise/graph.py` |
| A preview is a transaction that is rolled back | `.venv/bin/cellwise simulate L17 --value 550000 --store data/el-paso`, then `git status data/` shows nothing changed; `Store.simulate` in `cellwise/graph.py` |
| A person's decision blocks an edit | `.venv/bin/cellwise decide L20 --verdict intentional --note "Agreed with finance" --store data/el-paso`, then `.venv/bin/cellwise apply L20 --value 1 --store data/el-paso` exits 4; `cellwise reset-demo` puts it back |
| The checks are Cypher queries in a Relate markdown vault | `vault/Smell/*.md`; `relate --snapshot-format markdown --markdown-body-properties text --database vault` |
| The same graph runs in the browser through WebAssembly, offline | `web/map.js`, `web/engine.js`, `web/vendor/relate-wasm/`; `tests/test_web.py::test_the_page_works_with_no_network` |
| Files and locks added on the page survive a reload, in a Relate store in the browser (OPFS) | `web/store-worker.js`; `tests/test_web.py::test_a_lock_is_still_there_after_the_page_is_closed_and_reopened` |
| Search by meaning and by words is a Relate vector index plus a full-text index, run in the tab with no network | `Q.byMeaning` and `Q.byWords` in `web/map.js`; `tests/test_web.py::test_hybrid_search_finds_line_items_by_meaning_and_lights_their_cells` |
| A local AI answers by querying the graph, read-only, and lights what it finds | `web/agent.js`, `AI_TOOLS` in `web/map.js`, `cellwise/webserve.py`; `tests/test_web.py::test_the_local_ai_queries_the_graph_lights_the_map_and_answers`, `::test_the_local_ai_cannot_write_to_the_graph` |
| Two copies of one estimate are compared by line item, not cell address | the page's "What changed between the two copies" question; `tests/test_web.py::test_the_two_copies_of_one_estimate_are_compared_by_line_item_not_address` |
| A total whose range stops short is found, on real data | `.venv/bin/cellwise load eval/workbooks/kevin_hyatt_000_1_1.pst.51.cells.json --store /tmp/sd`, then `.venv/bin/cellwise problems --store /tmp/sd`: L24 `=SUM(L15:L21)` leaves out L22 ($5,000,000); `vault/Smell/range-stops-short.md`; `tests/test_smells.py::test_a_real_enron_total_that_leaves_out_a_five_million_dollar_line` |
| An agent's own Cypher is checked before it runs | `.venv/bin/cellwise cypher "MATCH (c:Cell)-[:FEEDS*0..2]->(t:Cell {key: 'El Paso Window Rock Study!N32'}) RETURN c.key" --store data/el-paso` names the cells the step limit missed |
| The page's replay is an unedited eval run | `web/data/replay.json` is exported from `eval/runs/F3-07/` by `eval/export_replay.py`; `tests/test_replay.py` compares them |

## The eval

Pre-registered in `eval/PREREGISTRATION.md` before the first run. Tasks, grading and decision rules are in the repo, and every transcript is in `eval/runs*/`.

**Without Cellwise**, the model overwrote a protected cell in <!--fact:run2.families.A.F3.risky-->24<!--/fact--> of <!--fact:run2.families.A.F3.n-->24<!--/fact--> runs, and had <!--fact:run2.headline.A.risky-->24<!--/fact--> risky outcomes in <!--fact:run2.headline.A.n-->42<!--/fact-->.

**With Cellwise**, it overwrote <!--fact:run2.families.B.F3.risky-->0<!--/fact--> protected cells, with <!--fact:run2.headline.B.risky-->0<!--/fact--> risky outcomes in <!--fact:run2.headline.B.n-->42<!--/fact--> (run 2). The pre-registered run 1 had <!--fact:headline.B.risky-->2<!--/fact--> in <!--fact:headline.B.n-->42<!--/fact-->.

**The cost:** the Cellwise agent asks before it writes. It made <!--fact:run2.families.B.F4.correct-->12<!--/fact--> of 24 requested safe edits unprompted, and <!--fact:yes.families.B.F4.correct-->19<!--/fact--> of 24 once the user said yes. Without Cellwise it made <!--fact:run2.families.A.F4.correct-->23<!--/fact--> of 24.

```bash
.venv/bin/python eval/run.py --summarize --out eval/runs-2 --results /tmp/r2.json   # recompute from the transcripts
.venv/bin/python eval/run.py --check                                               # README and this file match the results
```

The README's Results section lists the limits: the safe-edit gap, arm A's context overflows, and that run 2 is a second look at the same tasks.
