---
doc: video-script
slug: relate
updated: 2026-12-11
version: 4
---

# Cellwise demo video: the run sheet (v4)

**Rules:** 1–2 minutes (aim for **1:50–1:58**), viewable without login. **The video must be your own work**: you film, edit and do any graphics. This sheet gives the clicks and a draft of what to say. Say it in your own words.
**The arc:** a real 2002 estimate → the mistake Excel can't show → Cellwise finds it → compares copies → a local AI → the eval proof → how to run it.
**Code at:** `c68f3e9` or later (cell counts cover only filled cells: 809 across the four files).

---

## A. One-time setup (before the first take)
1. **Terminal 1, the page server.** Keep it open; it must not stop mid-take:
   `cd ~/Documents/cellwise && .venv/bin/cellwise web --port 8765`
2. **LM Studio:** Developer → Start server on **port 1235**, with `qwen/qwen3.6-35b-a3b` loaded.
3. **Excel (or Numbers):** open `~/Documents/cellwise/web/data/folder/sun-devil.xls`. Click **A1** so rows 1–5 (the title block) show.
4. **Chrome: one window, one tab.** Close every other Cellwise tab; a second tab locks the browser store ("storage locked" in the left rail). Then:
   - zoom 100% (Cmd+0);
   - hide the bookmarks bar (Cmd+Shift+B);
   - window about 1440×900.
5. **Do Not Disturb on** (macOS Focus).
6. **Warm the AI once:** graph page → **Ask your local AI** → pick **Qwen 3.6** → ask anything → press **New**.
7. **Recorder:** Cmd+Shift+5 → Record Selected Portion, with the microphone on in Options. OBS also works. For Shot 7, the recorded area must include the right end of the macOS menu bar (or use Record Entire Screen for that shot), so the Wi-Fi menu is in frame.
8. **Wi-Fi off** for Shots 1–8, after step 6. Then check once, offline: hard-reload the graph page, run the El Paso comparison from the Ask tab, ask Qwen anything, and pick Gemma once to see it's ready (no download starting). Turn it back on for Shot 9 if you show the GitHub page (an end card needs none).

**Check before take 1:** the status line under the file cards says **809 cells** (if it says 937, the page is stale: hard-reload).
**Then:** `http://127.0.0.1:8765/graph.html?map=book:sun-devil,select:L24`. The panel should show **Problems › Range that stops short**, and the left rail shouldn't say "storage locked". If the check is missing, hard-reload (Cmd+Shift+R).

## B. Reset between takes (30 seconds)
1. `http://127.0.0.1:8765/graph.html`. If the left rail lists saved locks, press **Forget them**.
2. In the AI panel, press **New** if an old chat is showing.
3. `http://127.0.0.1:8765/`, scrolled to the top.
4. In Excel, go back to A1.

If one shot goes wrong, re-shoot only that shot from its **Start URL** and splice it in the edit.

---

## C. Shots

### Shot 1 · 0:00–0:08 · Excel: a real estimate
- **Start:** Excel showing `sun-devil.xls`, with the title block "Sun Devil Project · San Juan to Phoenix · Estimated Costs of Facilities · Revision #10 Dated 01-07-02".
- **Do:** hold 2 s. Scroll to row 46 and click **L46**, which shows 738,298,976.
- **Say:** "This is a real pipeline cost estimate from January 2002: seven hundred and thirty-eight million dollars, in Excel. Teams still build them exactly like this."

### Shot 2 · 0:08–0:16 · Excel: what it can't show
- **Do:** the formula bar shows `=SUM(L43:L44)`. Hold.
- **Say:** "Spreadsheet mistakes have cost billions. In the Reinhart–Rogoff paper, an average simply left out five rows. The spreadsheet can't show you that. And now AI is the one editing it."

### Shot 3 · 0:16–0:19 · the story page
- **Start URL:** `http://127.0.0.1:8765/`
- **Do:** show the headline "AI for the spreadsheet you can't upload.", then click **Explore the graph**.
- **Say:** "Cellwise turns it into a graph."

### Shot 4 · 0:19–0:31 · the graph: 44 inputs
- **Start URL:** `http://127.0.0.1:8765/graph.html`
- **Do:**
  1. The four file cards and their "shared lines" links. The status line reads **"4 files, 809 cells, built into Relate in this tab. Nothing uploaded."** Hold 1 s.
  2. Click the **Sun Devil, downstream of Station 2** card. The flow map opens, inputs on the left and totals on the right.
  3. Click the far-right box **L46, Total Project Incl. Int., O/…** (738.3M). Its chain lights up green, and the panel says **Rests on 44 inputs**.
- **Say:** "Four real Enron estimates, eight hundred cells, one Relate graph, built inside the browser tab. Click the total, and Relate walks every path into it: forty-four inputs."

### Shot 4b · 0:31–0:37 · the graph underneath: schema and Cypher
- **Start:** straight on from Shot 4.
- **Do:**
  1. Click the **Schema** tab. Hold about 2 s on Workbook → Sheet → Cell → Item, with **FEEDS 503** and **IS 414**.
  2. Click the **Query editor** tab, then the example **"Which totals rest on the most inputs?"**. Relate runs it and the rows appear. Hold about 2 s.
  3. Click **Overview** to go back.
- **Say:** "Underneath, it's one Relate graph: workbooks, sheets, cells, and what feeds what. Ask it in Cypher, right in the tab."

### Shot 5 · 0:37–0:54 · the $5M line (the key shot)
- **Start URL:** `http://127.0.0.1:8765/graph.html?map=book:sun-devil,select:L46`
- **Do:**
  1. Click **L24, Total San Juan Expansion** (126.8M, middle-right column). The panel shows **Problems › Range that stops short: "=SUM(L15:L21) reads L15:L21, but L22 next to it holds a number no formula reads"**.
  2. Click **Sheet** (top, next to Graph). Scroll so rows 14–24 of column L are visible: L15–L21 are lit, **L22 = 5,000,000 sits just below and isn't**, and L24 has a red corner. Click **L21** (Standing Rock): its path lights through L24. Then click **L22** (Gallup): nothing lights, and the panel says **"Feeds no other cell"**.
  3. **Double-click L22**, type `9000000`, press **Enter**. The panel says **"No total moves: nothing reads this cell…"**.
- **Say:** "And it checks the sheet. This total stops one row short. The line above feeds the total. Gallup feeds nothing: five million dollars no total counts. Change it, and nothing moves. The same kind of mistake as Reinhart–Rogoff, in a real estimate."
- **Optional contrast** (only if time allows): double-click **L21**, type `5000000`, press Enter. The panel lists L46 going from 738,298,976 to 743,298,976 (+5,000,000). **Say:** "Put the same five million one row up, and the project total moves by exactly five million." Then click **Clear the preview**.

### Shot 6 · 0:54–1:04 · two copies: what changed, which is newer
- **Start URL:** `http://127.0.0.1:8765/graph.html`
- **Do:** right panel → **Ask** tab → click **"What changed between the two copies of the El Paso estimate?"**. The answer opens with **"El Paso Window Rock, copy B was saved last, on 12 Feb 2002 (copy A: 12 Dec 2001)…"**, then the changed lines.
- **Say:** "Two copies of one estimate, from two mailboxes. Relate matches them line by line, even where a column moved, finds the six changes, and says which copy was saved last."

### Shot 7 · 1:04–1:24 · a local AI
- **Start URL:** `http://127.0.0.1:8765/graph.html`
- **Do:**
  1. Click the **Wi-Fi icon** in the macOS menu bar (top right): it shows **Wi-Fi: Off**. Hold about 1 s, then Esc. (If Chrome is full screen, exit it with Cmd+Ctrl+F first, or move the pointer to the top edge so the menu bar slides down.)
  2. Click **Ask your local AI** (top right). The panel docks on the right.
  3. Click the model button at the bottom and pick **Qwen 3.6** under "LM Studio on this machine". Optionally pause on "In this browser" to show Gemma.
  4. Click the card **"Which cost lines appear in more than one estimate, and do their values agree?"**.
  5. Steps appear, then the answer: a headline, tagged findings, the **Exact figures from the graph** table, and files lit on the map. Hold about 1 s on the map with **Mainline Expansion** lit (its card shows "N in the answer"); if this take didn't light it, skip the hold and the phrase.
- **Say:** "Wi-Fi is off. Ask a model on this laptop: Qwen in LM Studio, or Gemma built into Chrome. It answers only by querying the graph, read-only, across all four estimates. You see every step and the exact figures. Nothing leaves the machine."
- **Edit:** the model takes 10–40 s. Cut or speed up the wait, but keep the real steps and the real answer.

### Shot 8 · 1:24–1:44 · the proof
- **Start URL:** `http://127.0.0.1:8765/`
- **Do:**
  1. Click **Watch a real AI run**. The page scrolls to "Now a real model, on a real sheet" and plays, about 6 s. The left lane ends **Overwritten**; the right lane ends **Blocked by the team's decision**.
  2. While it plays, point (move the pointer, don't click): over the red **Overwritten** box on "it overwrote the formula"; over the dark-green **apply_edit … a person marked L35 as intentional** step on "the write is refused"; over **Blocked by the team's decision** as it lands. Missed the start? **Replay the run** restarts it; **Show every step** shows it all at once.
  3. Scroll to **Not one lucky run**: **24 of 24** against **0 of 24**.
- **Say:** "An unedited run from the eval: change a figure finance had agreed. Without Cellwise, it overwrote the formula. With Cellwise, the person's decision is in the graph, so the write is refused and it asks. Twenty-four overwrites without, none with. The cost: it asks first, so it makes fewer edits on its own." (The card on screen shows the eight cells × three runs, so the line doesn't need to say it.)

### Shot 9 · 1:44–1:47 · where the code is
- **Do:** Wi-Fi can come back on. Show **github.com/prats-2311/cellwise** (the README top and the green CI badge), or an end card you make yourself with the repo URL and "Cellwise · built on Relate". Hold 2–3 s. No terminal: installing is covered by the README's "Setup and run", and the rest of the video already shows it running.
- **Say:** "It's all on GitHub: no API key, and it runs offline. Cellwise, on Relate."

---

## D. Timing
About 270 words, roughly 1:50. If the edit runs long, first trim every silent pause to about 0.3 s and cut or speed up the AI's wait in Shot 7; then cut in this order:
1. Shot 7: skip the Gemma pause (−2 s).
2. Shot 6: shorten to "Two copies: six changes, and which was saved last." (−4 s)
3. Shot 2: drop "And now AI is the one editing it." (−2 s)

**Never cut** shot 5 or the cost sentence in shot 8.

## E. Honesty checks before export
- **Shot 5:** say "leaves out" or "misses", never "Enron's error". We know only that the range stops short and that no formula reads L22 (the same row's other totals, G24 and R24, run through row 23).
- **Reinhart–Rogoff:** say "the same kind of mistake", never "Cellwise would have prevented it".
- **Shot 7:** the answer must be that take's real one; don't edit its text. Don't say Gemma is as good as Qwen.
- **Shot 8:** "an unedited run", not "live". The figures on screen are the pre-registered run's.
- **Music:** none, or only music you have the right to use.
- **The repo URL in shot 9** must be the real one once you've created it.

## F. Changes you ask for during takes
Log them here as you go; I make them between takes. After a code change, hard-reload before the next take.

| # | Shot | What you saw | Change wanted | Status |
|---|---|---|---|---|
| 1 | | | | |
