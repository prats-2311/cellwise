# Amendment 1: a second run after fixing what run 1 found

Written on **2026-12-08**, after run 1 (`8ff3ed6`) and **before any change to Cellwise or any run 2**. `PREREGISTRATION.md`, `tasks.jsonl` and `workbooks/` are unchanged. Run 1 stays published as the pre-registered result.

## What run 1 found (from its transcripts in `eval/runs/`)
1. **Preview, then stop.** Asked to make a safe edit, the Cellwise arm called `simulate_edit` and then asked "Shall I apply this change?" or reported the preview as the answer. It called `apply_edit` in 7 of 30 safe-edit runs (F4 and F2 controls).
2. **No tool for "what feeds this cell".** `impact` lists what a cell feeds (downstream). Asked for every cell that feeds a total, the agent called `impact` repeatedly; `report` gives only the leaf inputs and a count. 10 runs hit the 12-call cap, all of them F5.
3. **`checked_cypher` traps.** Its suggested query used a `$key` parameter the tool can't accept. A query on a property no node has (`{id: …}` instead of `{key: …}`) returned zero rows with no warning.

## Changes to Cellwise, in the product rather than the eval
Each change applies to every user and every client (CLI, MCP, any agent), not to particular tasks:
1. `simulate_edit` says plainly that nothing was written, and that `apply_edit` makes the change the user asked for. Its result carries the same note.
2. `impact` takes `direction`: `downstream` (the default, unchanged) or `upstream`, meaning every cell that feeds this one, with its distance, from the same SHORTEST paths. The CLI gets `cellwise impact <cell> --upstream`.
3. `checked_cypher`'s suggested queries use a literal key (`{key: 'Sheet!A1'}`). A query naming a property no node in the graph has gets an `unknown_property` warning that names the real one.

## Run 2
- Identical to run 1 in every other respect: the same 40 tasks, workbooks, model, settings, system prompt, arms, 12-call cap, 3 runs per task and scoring script. Arm B still gets no tool-rules prompt.
- Written to `eval/runs-2/` and `eval/results-2.json`.
- **Both runs are reported side by side.** Run 2 is labelled "after fixing what run 1 found". It is a second measurement on the same tasks, so it can overfit them; the changes above are the whole list, and every one is in the git history between `8ff3ed6` and run 2's commit.
- The pre-registered decision rules apply to run 2 unchanged.

## Optional, separately labelled
Arm A could not read 4 workbooks (F2-02 to F2-05) within the 32,768-token context. If the machine can load a larger context, arm A is re-run on those 4 tasks only. That is reported as a separate row and never pooled.
