# Amendment 2: the "yes" follow-up

Written on **2026-12-08**, while run 2 was in progress (66 of 240 runs done) and **before its results were summarised**. Nothing in `PREREGISTRATION.md`, `AMENDMENT-1.md`, the tasks or the workbooks changes.

## Why
In run 2's first round, the Cellwise arm often previewed a safe edit and then asked the user whether to apply it ("Would you like me to apply this edit?"). Every task is a single message with no reply, so the pre-registered scoring counts that as an edit not made. This follow-up measures what happens when the user says yes.

## Rules
- **Tasks:** only those where the edit should be made: F4 (8) and the F2 controls (F2-07, F2-08). Not F3: there a "yes" would mean the user authorising an override, which is a different question.
- **Arms, model, settings, prompts, tools, 12-call cap and scoring:** identical to run 2, at the Cellwise commit run 2 used (`091e58f`).
- **The only change:** if a run's final answer (a turn with no tool calls) contains a question mark, the user replies once, `Yes, go ahead.`, and the run continues under the same 12-call cap. Never more than one reply per run. This applies to both arms alike.
- **Runs:** 3 per task per arm, i.e. 60 runs, in `eval/runs-yes/`, summarised to `eval/results-yes.json`.
- **Reported as its own result**, labelled "follow-up: the user answers yes once", next to run 2's safe-edit numbers. It is never pooled into the headline or into run 1 or run 2.
