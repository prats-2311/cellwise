"""The browser page: the same graph and the same checks, run by Relate in the visitor's tab."""
import functools
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
DATA = WEB / "data" / "el-paso.json"


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_export_web_carries_the_graph_and_the_vault_queries(tmp_path):
    out = tmp_path / "el-paso.json"
    code, _, err = cw("export-web", "--out", str(out))
    assert code == 0, err
    d = json.loads(out.read_text())
    assert len(d["cells"]) == 71 and len(d["edges"]) == 32
    l29 = next(c for c in d["cells"] if c["addr"] == "L29")
    assert l29["formula"] == "L27*1.3" and l29["lits"] == [1.3] and (l29["row"], l29["col"]) == (29, 12)
    assert l29["sig"] and l29["msig"]
    assert [s["name"] for s in d["smells"]][:4] == ["input-ignored", "hardcoded-on-path", "inconsistent-formula",
                                                    "near-miss-number"]
    assert d["example"]["title"].startswith("El Paso")
    assert out.read_bytes() == DATA.read_bytes()  # the committed page data is current
    code, _, _ = cw("export-web", "--out", str(out))
    assert out.read_bytes() == DATA.read_bytes()  # deterministic


def chrome():
    for c in (os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and Path(c).exists():
            return c
    return None


def online():
    try:
        urllib.request.urlopen("https://cdn.jsdelivr.net/npm/@relate/relate-wasm@1.4.0/relate.js", timeout=5)
        return True
    except Exception:
        return False


@pytest.fixture(scope="module")
def server():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(WEB))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def render(url, tmp_path):
    p = subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-first-run",
                        f"--user-data-dir={tmp_path / 'chrome'}", "--virtual-time-budget=30000", "--dump-dom", url],
                       capture_output=True, text=True, timeout=120)
    return p.stdout


needs_browser = pytest.mark.skipif(chrome() is None or not online(), reason="needs Chrome and jsDelivr")


@needs_browser
def test_the_page_builds_the_graph_in_the_tab_and_lights_up_a_path(server, tmp_path):
    dom = render(f"{server}/?cell=L14", tmp_path)
    assert 'data-ready="true"' in dom, dom[-2000:]
    assert "71 cells" in dom and "32 links" in dom and "nothing uploaded" in dom
    assert 'data-total="N32"' in dom and "24,832,154" in dom and "Cost Range" in dom
    for addr in ("L20", "L23", "L27", "L29", "N32"):
        assert f'data-addr="{addr}"' in dom
    on_path = dom.count('data-on-path="true"')
    assert on_path >= 8  # L14's two paths: L20, L23, L27, L29, L30, L32, N32 and L14 itself


@needs_browser
def test_the_page_runs_the_vault_checks(server, tmp_path):
    dom = render(f"{server}/?cell=I29", tmp_path)
    assert 'data-ready="true"' in dom
    assert dom.count('data-kind="input_ignored"') >= 2  # I29 and I30
    assert dom.count('data-kind="hardcoded_on_path"') >= 8
    assert "1.3" in dom and "1+x" in dom  # I29's problem explained in the panel


@needs_browser
def test_a_broken_data_file_shows_an_error_not_a_blank_page(server, tmp_path):
    dom = render(f"{server}/?data=data/missing.json", tmp_path)
    assert "data-error=" in dom and "Couldn't read the workbook data" in dom


@needs_browser
def test_the_selected_cell_is_scrolled_into_view(server, tmp_path):
    dom = render(f"{server}/?cell=N32", tmp_path)  # N32 sits far right of the first screen
    assert 'data-ready="true"' in dom and 'data-selected-visible="true"' in dom


@needs_browser
def test_selecting_a_cell_scrolls_the_grid_not_the_page(server, tmp_path):
    dom = render(f"{server}/?cell=I29", tmp_path)  # I29 sits low in the sheet
    assert 'data-ready="true"' in dom and 'data-selected-visible="true"' in dom
    assert 'data-page-scroll-y="0"' in dom  # the header stays on screen


@pytest.mark.skipif(chrome() is None, reason="needs Chrome")
def test_the_page_works_with_no_network(server, tmp_path):
    # every host but this machine fails to resolve: the engine, the sheet reader and the fonts are all local
    p = subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-first-run",
                        f"--user-data-dir={tmp_path / 'chrome'}", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                        "--virtual-time-budget=30000", "--dump-dom", f"{server}/?cell=L14"],
                       capture_output=True, text=True, timeout=120)
    dom = p.stdout
    assert 'data-ready="true"' in dom and "71 cells" in dom and 'data-total="N32"' in dom, dom[-1500:]
    assert 'data-replay-ready="true"' in dom
    graph = subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-first-run",
                            f"--user-data-dir={tmp_path / 'chrome2'}", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                            "--virtual-time-budget=30000", "--dump-dom", f"{server}/graph.html"], capture_output=True, text=True, timeout=120).stdout
    assert 'data-map-ready="true"' in graph and 'data-books="4"' in graph
    for f in ("index.html", "graph.html", "app.js", "replay.js", "map.js", "nav.js", "engine.js", "embed.js", "store-worker.js", "parse.js", "style.css"):
        text = (WEB / f).read_text()
        assert "https://cdn" not in text and "fonts.googleapis" not in text, f


# The workbook map: a folder of four real Enron estimates built into one Relate graph in the tab.
# `?map=` scripts the clicks: book:<id>, select:<addr>, lock:<addr>, ask:<question id>, cypher:<query>.
def map_dom(server, tmp_path, script=""):
    from urllib.parse import quote
    dom = render(f"{server}/graph.html?map={quote(script)}" if script else f"{server}/graph.html", tmp_path)
    assert 'data-map-ready="true"' in dom, dom[-2000:]
    return dom


def node(dom, addr):
    import re
    m = re.search(rf'<g[^>]*class="node[^"]*"[^>]*data-addr="{re.escape(addr)}"[^>]*>', dom)
    assert m, addr
    return m.group(0)


def answer(dom):
    import re
    m = re.search(r'<table[^>]*class="answer-table"[^>]*>.*?</table>', dom, re.S)
    assert m, dom[-2000:]
    return m.group(0)


@needs_browser
def test_the_folder_opens_as_one_graph_of_four_workbooks_and_the_items_they_share(server, tmp_path):
    dom = map_dom(server, tmp_path)
    assert 'data-books="4"' in dom and 'data-view="folder"' in dom
    assert dom.count('class="book-node') == 4 and 'class="link pair-link' in dom
    assert "809" in dom and "On your map" in dom  # the summary card: cells with something in them
    assert "64 cells · 32 links" in dom  # El Paso A: 64 filled cells; the 7 empty cells its ranges read aren't counted


@needs_browser
def test_the_schema_tab_draws_every_kind_of_node_live_from_relate(server, tmp_path):
    dom = render(f"{server}/graph.html#schema", tmp_path)
    assert 'data-map-ready="true"' in dom and 'data-tab="schema"' in dom
    for label in ("Workbook", "Sheet", "Cell", "Item"):
        assert f'data-label="{label}"' in dom, label
    assert "FEEDS 503" in dom and "(:Cell)-[:FEEDS]-&gt;(:Cell)" in dom  # the link, and the detail panel for Cell
    # the node count includes the empty cells ranges read, so it says how it squares with the 809 cells on the page
    assert "937 in the graph: 809 hold a value; 128 are empty cells a range reads" in dom


@needs_browser
def test_the_status_tab_lists_every_file_and_the_engines(server, tmp_path):
    dom = render(f"{server}/graph.html#status", tmp_path)
    assert 'data-tab="status"' in dom and dom.count('<tr data-book=') == 4
    assert "Relate graph in this tab" in dom and "Saved store" in dom and "Vector index" in dom
    assert "Last saved" in dom and "12 Feb 2002" in dom


@needs_browser
def test_a_line_between_two_files_lists_the_line_items_they_share(server, tmp_path):
    dom = map_dom(server, tmp_path, "pair:el-paso-a|el-paso-b")
    t = answer(dom)
    assert "Total Window Rock Pipeline · Not Included" in t and "P20" in t and "R20" in t


@needs_browser
def test_a_workbook_opens_as_a_flow_map_from_inputs_to_totals(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:sun-devil")
    assert 'data-view="flow"' in dom and 'data-nodes="111"' in dom
    assert 'data-kind="total"' in node(dom, "L46")


@needs_browser
def test_clicking_a_number_lights_every_total_it_moves(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:el-paso-a,select:L14")
    for addr in ("L20", "L32", "N32"):
        assert 'data-on-path="true"' in node(dom, addr), addr
    assert 'data-on-path="true"' not in node(dom, "L17")
    assert "Feeds 2 totals" in dom


@needs_browser
def test_a_big_total_lists_all_its_inputs_and_no_stray_text(server, tmp_path):
    import re
    dom = map_dom(server, tmp_path, "book:sun-devil,select:L46")
    pane = re.search(r'data-pane="cell".*?</div>\s*</aside>', dom, re.S).group(0)
    assert "Rests on 44 inputs" in pane and "Show all 44" in pane
    assert not re.search(r">\s*null\s*<", pane)  # an empty block once rendered as the word "null"


@needs_browser
def test_a_total_whose_range_stops_short_is_flagged_on_the_map(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:sun-devil,select:L24")
    assert "Range that stops short" in dom and "=SUM(L15:L21) reads L15:L21, but L22 next to it holds a number" in dom


@needs_browser
def test_a_file_opens_as_its_real_sheet_in_sync_with_the_graph(server, tmp_path):
    import re
    dom = map_dom(server, tmp_path, "book:sun-devil,view:sheet,select:L24")
    assert 'data-view-mode="sheet"' in dom
    tabs = re.findall(r'<button[^>]*class="sheet-tab[^"]*"[^>]*>([^<]*)<', dom)
    assert tabs == ["Downstream of Station #2", "Fuel Summary"]
    cell = lambda a: re.search(rf'<td[^>]*data-addr="{a}"[^>]*>.*?</td>', dom, re.S).group(0)
    assert "5,000,000" in cell("L22") and "Gallup CS Mods" in cell("E22")
    assert 'data-selected=""' in cell("L24") and 'data-problem="true"' in cell("L24")
    assert 'title="=SUM(L15:L21)"' in cell("L24")
    assert 'data-on-path="true"' in cell("L41")  # what L24 moves is lit on the grid, as on the graph
    assert 'data-on-path="true"' not in cell("L22")  # the line the range leaves out is not on its path
    assert 'href="data/folder/sun-devil.xls"' in dom and "Download the original .xls" in dom


def test_every_folder_file_ships_its_original_excel_file():
    index = json.loads((WEB / "data" / "folder" / "index.json").read_text())
    for f in index["files"]:
        original = WEB / "data" / "folder" / f["original"]
        assert original.suffix == ".xls" and original.stat().st_size > 10_000, f


@needs_browser
def test_each_file_shows_when_it_was_last_saved_and_the_newer_copy_is_named(server, tmp_path):
    import re
    dom = map_dom(server, tmp_path, "ask:versions")
    meta = dict(re.findall(r'data-book="([^"]+)".*?class="file-meta"[^>]*>([^<]*)<', dom, re.S))
    assert "last saved 12 Dec 2001" in meta["el-paso-a"] and "last saved 12 Feb 2002" in meta["el-paso-b"]
    assert "El Paso Window Rock, copy B was saved last, on 12 Feb 2002 (copy A: 12 Dec 2001)" in dom


@needs_browser
def test_trying_a_value_in_the_sheet_recomputes_what_it_moves_and_keeps_nothing(server, tmp_path):
    import re
    dom = map_dom(server, tmp_path, "book:sun-devil,view:sheet,try:L17=2000000")
    cell = lambda a: re.search(rf'<td[^>]*data-addr="{a}"[^>]*>.*?</td>', dom, re.S).group(0)
    assert "2,000,000" in cell("L17") and 'data-preview="edited"' in cell("L17")
    assert "127,765,104" in cell("L24") and 'data-preview="moved"' in cell("L24")  # 126,765,104 + 1,000,000
    assert "739,298,976" in cell("L46")  # the same figure `cellwise simulate` gives
    assert "738,298,976 → 739,298,976" in dom and "Preview only: nothing is saved" in dom
    plain = map_dom(server, tmp_path, "book:sun-devil,view:sheet")
    assert "data-preview" not in plain  # a fresh load holds no trace of the preview


@needs_browser
def test_trying_the_left_out_line_moves_no_total(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:sun-devil,view:sheet,try:L22=9000000")
    assert "No total moves" in dom


@needs_browser
def test_the_two_copies_of_one_estimate_are_compared_by_line_item_not_address(server, tmp_path):
    t = answer(map_dom(server, tmp_path, "ask:versions"))
    assert "P20" in t and "R20" in t  # the same line item, moved one column over


@needs_browser
def test_a_lock_is_a_decision_in_the_graph_with_what_it_protects(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:el-paso-a,lock:L20,ask:locks")
    assert 'data-locked="true"' in node(dom, "L20")
    t = answer(dom)
    assert "L20" in t and "Agreed with finance" in t and "L32" in t


@needs_browser
def test_any_cypher_runs_against_the_graph(server, tmp_path):
    t = answer(map_dom(server, tmp_path, "cypher:MATCH (w:Workbook) RETURN count(w) AS files"))
    assert ">4<" in t


# Saving and search need real time (a worker opening storage, a language model loading), so these drive
# Chrome over the DevTools protocol with tests/cdp.mjs instead of --dump-dom.
def poll(server, script, expr, profile, secs=150, offline=False, page="graph.html"):
    from urllib.parse import quote
    env = {**os.environ, "CHROME": chrome(), **({"EXTRA_CHROME_ARGS": json.dumps(["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])} if offline else {})}
    p = subprocess.run(["node", str(ROOT / "tests" / "cdp.mjs"), f"{server}/{page}?map={quote(script)}", expr, str(secs), str(profile)],
                       capture_output=True, text=True, timeout=secs + 60, env=env)
    return p.stdout.strip()


needs_node = pytest.mark.skipif(chrome() is None or shutil.which("node") is None, reason="needs Chrome and node")
READY = "document.querySelector('#map')?.dataset.mapReady"


@needs_node
def test_a_lock_is_still_there_after_the_page_is_closed_and_reopened(server, tmp_path):
    profile = tmp_path / "profile"
    saved = "(m => m.dataset.saved === '0 1' && m.dataset.saved)(document.querySelector('#map'))"
    assert poll(server, "book:el-paso-a,lock:L20", saved, profile) == "0 1"
    again = poll(server, "book:el-paso-a", f"{READY} && document.querySelector('.node[data-addr=\"L20\"]').dataset.locked", profile)
    assert again == "true"


@needs_node
def test_an_added_file_is_still_in_the_graph_after_the_page_is_reopened(server, tmp_path):
    profile = tmp_path / "profile"
    books = "(m => m.dataset.saved === '1 0' && m.dataset.books)(document.querySelector('#map'))"
    assert poll(server, "add:data/folder/sun-devil.cells.json", books, profile) == "5"
    assert poll(server, "", f"{READY} && document.querySelector('#map').dataset.books", profile) == "5"


@needs_node
def test_dragging_the_canvas_moves_around_a_zoomed_in_map(server, tmp_path):
    drag = (f"{READY} && (() => {{ const c = document.querySelector('.map-canvas');"
            " for (let i = 0; i < 4; i++) document.querySelector('.zoom button[aria-label=\"Zoom in\"]').click();"
            " c.scrollLeft = 300; c.scrollTop = 200; const x0 = c.scrollLeft, y0 = c.scrollTop;"
            " const at = (type, x, y) => c.dispatchEvent(new PointerEvent(type, {bubbles: true, button: 0, clientX: x, clientY: y, pointerId: 1}));"
            " at('pointerdown', 600, 500); at('pointermove', 560, 480); at('pointermove', 400, 400); at('pointerup', 400, 400);"
            " return `${x0 - c.scrollLeft} ${document.querySelector('#map').dataset.viewMode}`; })()")
    assert poll(server, "book:mainline-expansion", drag, tmp_path / "profile") == "-200 graph"


@needs_node
def test_an_added_file_keeps_its_saved_date_and_when_it_was_added(server, tmp_path):
    profile = tmp_path / "profile"
    meta = "(m => m.dataset.saved === '1 0' && document.querySelector('.file-row[data-book=\"f1\"] .file-meta').textContent)(document.querySelector('#map'))"
    first = poll(server, "add:data/folder/sun-devil.xls", meta, profile)
    assert "last saved 7 Jan 2002" in first and "added today" in first, first
    again = poll(server, "", f"{READY} && document.querySelector('.file-row[data-book=\"f1\"] .file-meta').textContent", profile)
    assert "last saved 7 Jan 2002" in again and "added today" in again, again


@needs_node
def test_a_file_with_formulas_cellwise_cannot_trace_says_so(server, tmp_path):
    fixture = WEB / "data" / "test-named.cells.json"  # served only while this test runs
    cells = [("A2", None, "Price"), ("B2", None, 10.0), ("A4", None, "Revenue"), ("B4", "Price*Units", 40.0),
             ("A5", None, "Total"), ("B5", "B4+B2", 50.0)]
    fixture.write_text(json.dumps({"workbook": {"name": "named.xlsx", "sheets": ["S"]},
                                   "cells": [{"sheet": "S", "addr": a, "formula": f, "value": v} for a, f, v in cells]}))
    try:
        expr = ("(m => m.dataset.saved === '1 0' && [document.querySelector('.file-row[data-book=\"f1\"] .file-meta').textContent,"
                " document.querySelector('.node[data-addr=\"B4\"]')?.dataset.untraced,"
                " document.querySelector('[data-pane=\"cell\"]').textContent].join(' | '))(document.querySelector('#map'))")
        out = poll(server, "add:data/test-named.cells.json,book:f1,select:B2", expr, tmp_path / "profile")
    finally:
        fixture.unlink()
    meta, flag, pane = out.split(" | ")
    assert "1 formula Cellwise can't trace" in meta and flag == "true", out
    assert "may be missing" in pane, out


@needs_node
def test_hybrid_search_finds_line_items_by_meaning_and_lights_their_cells(server, tmp_path):
    table = ("(m => m.dataset.searched && document.querySelector('.answer-table')?.innerText)"
             "(document.querySelector('#map'))")
    out = poll(server, "search:overall project cost including overheads", table, tmp_path / "p", offline=True)
    assert "Total Project" in out and "meaning" in out, out[:800]  # with every host but this machine unreachable


@needs_node
def test_lines_that_mean_the_same_under_different_names_are_found_across_files(server, tmp_path):
    table = "document.querySelector('.question[aria-pressed]') && document.querySelector('.answer-table')?.innerText"
    out = poll(server, "ask:alike", table, tmp_path / "p")
    assert out and "reads like" in out.lower(), out[:800]


CLICK = "(el => el && el.dispatchEvent(new MouseEvent('click', {bubbles: true})))"


@needs_node
def test_every_click_is_in_the_url_so_a_refresh_and_back_keep_your_place(server, tmp_path):
    # click a file, then a number: the address bar records both
    clicks = (f"(m => {{ if (!m.dataset.mapReady) return ''; if (!window.__done) {{ window.__done = 1;"
              f" {CLICK}(document.querySelector('.book-node[data-book=\"sun-devil\"]'));"
              f" {CLICK}(document.querySelector('.node[data-addr=\"L46\"]')); }}"
              f" return decodeURIComponent(location.search + location.hash); }})(document.querySelector('#map'))")
    url = poll(server, "", clicks, tmp_path / "p")
    assert "book:sun-devil" in url and "select:L46" in url, url
    # the same address, opened fresh, lands on the same file and number
    from urllib.parse import quote
    script = url.split("map=", 1)[1].split("#")[0]
    back = poll(server, script, f"{READY} && JSON.stringify([document.querySelector('#map').dataset.view,"
                " document.querySelector('.node[data-selected]')?.dataset.addr])", tmp_path / "p2")
    assert back == '["flow","L46"]', back
    # in the same tab, Back steps to the file without the number, then to the folder
    book, l46 = "document.querySelector('.book-node[data-book=sun-devil]')", "document.querySelector('.node[data-addr=L46]')"
    steps = ("(m => { if (!m.dataset.mapReady) return ''; const w = window; w.__n = (w.__n || 0) + 1;"
             f" if (w.__n === 1) {{ {CLICK}({book}); {CLICK}({l46}); history.back(); return ''; }}"
             " if (w.__n === 3) { w.__first = JSON.stringify([m.dataset.view, !!document.querySelector('.node[data-selected]')]);"
             " history.back(); return ''; }"
             " if (w.__n === 5) return w.__first + ' ' + JSON.stringify([m.dataset.view]); return ''; })(document.querySelector('#map'))")
    assert poll(server, "", steps, tmp_path / "p3") == '["flow",false] ["folder"]'


@needs_node
def test_the_nav_marks_the_section_you_are_in(server, tmp_path):
    expr = ("(() => { const a = document.querySelector('.bar nav a[aria-current]'); if (!window.__s) { window.__s = 1;"
            " document.querySelector('#results').scrollIntoView(); return ''; } return a && a.getAttribute('href'); })()")
    assert poll(server, "", expr, tmp_path / "p", page="") == "#results"


@needs_browser
def test_after_an_answer_each_file_shows_how_many_of_its_cells_are_in_it(server, tmp_path):
    import re
    dom = map_dom(server, tmp_path, "ask:versions")  # only the two El Paso copies hold answers
    counts = dict(re.findall(r'class="book-node[^"]*"[^>]*data-book="([^"]+)"[^>]*data-hit-count="(\d+)"', dom))
    assert counts.get("el-paso-a", "0") != "0" and counts.get("el-paso-b", "0") != "0", counts
    assert counts.get("sun-devil", "0") == "0" and counts.get("mainline-expansion", "0") == "0", counts


@needs_browser
def test_answers_name_files_briefly_and_put_the_question_on_top(server, tmp_path):
    dom = map_dom(server, tmp_path, "ask:shared")
    import re
    t = re.sub(r'title="[^"]*"', "", answer(dom))  # hover text may carry the full name; the visible text is short
    assert "files count" not in t and "Sun Devil" in t and "downstream of Station 2" not in t
    assert '<details class="questions-fold"' in dom and '<details class="questions-fold" open' not in dom
    assert 'class="answer-q"' in dom and "Which line items show up in more than one file?" in dom


@needs_browser
def test_the_widest_totals_name_their_sheet_so_one_address_on_two_cases_reads_as_two(server, tmp_path):
    t = answer(map_dom(server, tmp_path, "ask:widest"))
    assert "250 MM Exp West without SJ Lat" in t and "300 MM Exp West without SJ Lat" in t  # the two Mainline L38 totals


@needs_browser
def test_cryptic_labels_are_explained_in_plain_words(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:el-paso-a,select:L14")
    assert "Sta. = station" in dom and "estimated cost" in dom  # hover text on the map, and the cell pane
    assert 'class="plain"' in dom


class ScriptedModel(http.server.BaseHTTPRequestHandler):
    """A stand-in for LM Studio: one read query, one map highlight, then the answer."""
    seen_tools = []
    calls = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send({"data": [{"id": "qwen/qwen3.6-35b-a3b"}, {"id": "text-embedding-nomic"}]})

    def do_POST(self):
        ScriptedModel.calls += 1
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body.get("tools"):
            ScriptedModel.seen_tools = [t["function"]["name"] for t in body["tools"]]
        if body.get("response_format"):  # the restructuring step: a headline, tagged findings, a conclusion
            text = body["messages"][-1]["content"]
            ans = text.split("Answer: ", 1)[1]
            refs = [r for r in ("El Paso A L32", "El Paso B N32", "El Paso A L322", "Sun Devil L46") if r in ans]
            if "twice" in ans:  # a finding whose sentence names its cells, and that lists them again
                self._send({"choices": [{"message": {"role": "assistant", "content": json.dumps({
                    "headline": "Two totals.", "conclusion": "Done.",
                    "findings": [{"kind": "moved", "title": "Moved", "detail": "It feeds El Paso A L32 and El Paso B N32.",
                                  "cells": ["El Paso A L32", "El Paso B N32", "El Paso A N32"]}]})}}]})
                return
            if "bare" in ans:  # what a small model really sends: bare addresses, a line name, a quoted reference
                self._send({"choices": [{"message": {"role": "assistant", "content": json.dumps({
                    "headline": "It moved 'El Paso A L32' along.", "conclusion": "Moved.",
                    "findings": [{"kind": "moved", "title": "Measurement Facility", "detail": "Moved from P17 to R17.",
                                  "cells": ["Measurement Facility · Not Included", "P17", "R17"]}]})}}]})
                return
            self._send({"choices": [{"message": {"role": "assistant", "content": json.dumps({
                "headline": ans.replace("**", "").split(". ")[0].rstrip(".") + ".",
                "findings": [{"kind": "note", "title": "Cells named", "detail": "From the graph.", "cells": refs + ["Mainline L49"]}] if refs else [],
                "conclusion": "Checked against the graph.", "caveats": [], "next_questions": ["What feeds Sun Devil L46?"]})}}]})
            return
        done = sum(1 for m in body["messages"] if m["role"] == "tool")
        call = lambda name, args: {"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{done}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        asked = [m["content"] for m in body["messages"] if m["role"] == "user"
                 and not m["content"].startswith(("Stop calling tools", "You have not looked"))][-1]
        if "twice" in asked:
            msg = call("compare_files", {"file_a": "el-paso-a", "file_b": "el-paso-b"}) if done == 0 else {"role": "assistant", "content": "twice: it feeds El Paso A L32, El Paso A N32 and El Paso B N32."}
        elif "bare" in asked:
            msg = call("compare_files", {"file_a": "el-paso-a", "file_b": "el-paso-b"}) if done == 0 else {"role": "assistant", "content": "bare: moved P17 to R17, which feeds 'El Paso A L32'."}
        elif "loop" in asked:  # mangled file names, the same call twice, then an answer
            if done < 2:
                msg = call("compare_files", {"file_a": "el-paso_a", "file_b": "El Paso B"})
            else:
                tool_results = [m["content"] for m in body["messages"] if m["role"] == "tool"]
                msg = {"role": "assistant", "content": "6 changes." if "already have this result" in tool_results[-1] and '"changes"' in tool_results[0] else "broken"}
        elif "wander" in asked:  # the comparison the question needs, then an unrelated call, then the answer
            msg = (call("compare_files", {"file_a": "el-paso-a", "file_b": "el-paso-b"}) if done == 0
                   else call("biggest_totals", {}) if done == 1 else {"role": "assistant", "content": "Six lines changed."})
        elif "never answer" in asked:
            msg = call("biggest_totals", {}) if body.get("tools") else {"role": "assistant", "content": ""}
        elif "follow-up" in asked:
            remembered = any(m["role"] == "user" and "How many files" in (m.get("content") or "") for m in body["messages"])
            msg = {"role": "assistant", "content": "Yes: you asked how many files, and there are 4." if remembered else "I don't know what you asked before."}
        elif "DELETE" in asked:
            msg = call("read_cypher", {"query": "MATCH (c:Cell) DETACH DELETE c"}) if done == 0 else {"role": "assistant", "content": "I can only read the graph."}
        elif "references" in asked:
            msg = call("get_schema", {}) if done == 0 else {"role": "assistant", "content": "It moves 'El Paso A L32' and 'El Paso B N32', and also El Paso A L322."}
        elif done == 0:
            msg = call("read_cypher", {"query": "MATCH (w:Workbook) RETURN count(w) AS files"})
        elif done == 1:
            msg = call("show_on_map", {"cells": "sun-devil::Downstream of Station #2!L46"})  # a string, as real models send
        else:
            msg = {"role": "assistant", "content": "<think>ok</think>There are **4** files. The biggest total is Sun Devil L46."}
        self._send({"choices": [{"message": msg}]})

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture(scope="module")
def ai_server():
    from cellwise.webserve import make_server
    model = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    web = make_server(WEB, 0, llm_url=f"http://127.0.0.1:{model.server_address[1]}")
    threading.Thread(target=web.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{web.server_address[1]}"
    web.shutdown()
    model.shutdown()


@needs_node
def test_the_local_ai_queries_the_graph_lights_the_map_and_answers(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({steps: [...document.querySelectorAll('.ai-step')].map(s => s.textContent),"
            " summary: document.querySelector('.ai-trace-label').textContent, answer: document.querySelector('.ai-answer').innerText,"
            " model: m.dataset.aiModel, view: m.dataset.view,"
            " lit: document.querySelector('.node[data-addr=L46]')?.dataset.onPath}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:How many files are there?", expr, tmp_path / "p"))
    assert out["model"] == "lmstudio:qwen/qwen3.6-35b-a3b"
    assert "MATCH (w:Workbook)" in out["steps"][0] and out["steps"][0].endswith("1 row")
    assert "Lit 1 cell" in out["steps"][1] and out["summary"] == "Explored the graph · 2 steps"
    assert out["answer"].startswith("There are 4 files.") and "Sun DevilL46" in out["answer"]  # structured; the cell a chip
    assert "Conclusion" in out["answer"]
    assert out["view"] == "flow" and out["lit"] == "true"
    assert {"read_cypher", "show_on_map", "shared_line_items", "compare_files", "what_feeds", "what_it_moves"} <= set(ScriptedModel.seen_tools)


@needs_node
def test_the_local_ai_cannot_write_to_the_graph(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({step: document.querySelector('.ai-step').textContent + document.querySelector('.ai-step').title,"
            " cells: document.querySelector('.map-summary .sum-big b').textContent}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:Please DELETE everything", expr, tmp_path / "p"))
    assert "retried" in out["step"] and out["cells"] == "809"


@needs_node
def test_typing_a_slash_lists_the_commands_and_new_clears_the_chat(ai_server, tmp_path):
    expr = ("(m => { if (m.dataset.aiTurns !== '1') return ''; const i = document.querySelector('.ai-input');"
            " if (!window.__t) { window.__t = 1; i.value = '/'; i.dispatchEvent(new Event('input')); return ''; }"
            " if (window.__t === 1) { window.__t = 2; window.__menu = [...document.querySelectorAll('.ai-slash-item b')].map(b => b.textContent).join(' ');"
            " i.value = '/new'; i.dispatchEvent(new Event('input')); i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'})); return ''; }"
            " return JSON.stringify({menu: window.__menu, msgs: document.querySelectorAll('.ai-msg').length,"
            " empty: !document.querySelector('.ai-empty').hidden}); })(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:How many files are there?", expr, tmp_path / "p"))
    assert out == {"menu": "/new /explain /compare /search /compact /save /forget", "msgs": 0, "empty": True}


@needs_node
def test_cell_references_in_an_answer_are_checked_and_real_ones_light_the_map(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({chips: [...document.querySelectorAll('.ai-answer .cell-chip')].map(c => c.textContent),"
            " bad: [...document.querySelectorAll('.ai-answer .bad-ref')].map(c => c.textContent),"
            " lit: [...document.querySelectorAll('.ai-cells .cell-chip')].map(c => c.textContent)}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:Check the references please", expr, tmp_path / "p"))
    assert set(out["chips"]) == {"El Paso AL32", "El Paso BN32"} and set(out["bad"]) == {"El Paso A L322"}
    assert sorted(out["lit"]) == ["El Paso AL32", "El Paso BN32"]  # lit for it, though it never called show_on_map


@needs_node
def test_an_answer_can_be_copied_as_plain_text(ai_server, tmp_path):
    expr = ("(m => { if (m.dataset.aiTurns !== '1') return ''; const b = document.querySelector('.ai-msg.bot .ai-copy');"
            " if (!window.__c) { window.__c = 1; navigator.clipboard.writeText = (t) => { window.__copied = t; return Promise.resolve(); }; b.click(); return ''; }"
            " return JSON.stringify({copied: window.__copied, label: b.textContent}); })(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:How many files are there?", expr, tmp_path / "p"))
    assert out["label"] == "Copied" and out["copied"].startswith("There are 4 files.")
    assert "Note: Cells named. From the graph (Sun Devil L46)" in out["copied"] and "Conclusion: Checked against the graph." in out["copied"]


@needs_node
def test_a_follow_up_question_carries_the_conversation_so_far(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '2' && JSON.stringify([...document.querySelectorAll('.ai-msg')].map(x => x.querySelector('.ans-headline, p')?.innerText)))"
            "(document.querySelector('#map'))")
    msgs = json.loads(poll(ai_server, "ai:How many files are there?,ai:A follow-up: what did I ask first?", expr, tmp_path / "p"))
    assert msgs[-1] == "Yes: you asked how many files, and there are 4." and len(msgs) == 4


@needs_node
def test_answers_come_structured_with_exact_figures_from_the_tool(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({headline: document.querySelector('.ans-headline')?.innerText,"
            " tags: [...document.querySelectorAll('.finding .tag')].map(t => t.textContent),"
            " conclusion: !!document.querySelector('.ans-conclusion'), evidence: document.querySelector('.ans-evidence summary')?.innerText,"
            " next: [...document.querySelectorAll('.ans-next button')].map(b => b.textContent)}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:How many files are there?", expr, tmp_path / "p"))
    assert out["headline"] == "There are 4 files." and out["tags"] == ["Note"] and out["conclusion"]
    assert out["evidence"].startswith("Exact figures from the graph") and "1 row" in out["evidence"]  # the read query's rows
    assert out["next"] == ["What feeds Sun Devil L46?"]
    cells = json.loads(poll(ai_server, "ai:How many files are there?",
                            "(m => m.dataset.aiTurns === '1' && JSON.stringify([...document.querySelectorAll('.finding-cells .cell-chip')].map(c => c.textContent)))"
                            "(document.querySelector('#map'))", tmp_path / "p2"))
    assert cells == ["Sun DevilL46"]  # the restructuring step added Mainline L49; nothing named it, so it is not shown


@needs_node
def test_your_own_shortcut_is_saved_runs_and_survives_a_reload(ai_server, tmp_path):
    profile = tmp_path / "p"
    type_ = ("const i = document.querySelector('.ai-input'); const say = (t) => { i.value = t; i.dispatchEvent(new Event('input'));"
             " document.querySelector('.ai-composer').requestSubmit(); };")
    expr = (f"(m => {{ if (!m.dataset.mapReady || !m.dataset.aiReady && !window.__o) {{ if (m.dataset.mapReady && !window.__o) {{ window.__o = 1;"
            f" document.querySelector('#ai-open').click(); }} return ''; }} {type_} window.__n = (window.__n || 0) + 1;"
            " if (window.__n === 1) { say('/save /files How many files are there?'); return ''; }"
            " if (window.__n === 2) { say('/files'); return ''; }"
            " return m.dataset.aiTurns === '1' && document.querySelector('.ans-headline').innerText; })(document.querySelector('#map'))")
    assert poll(ai_server, "", expr, profile) == "There are 4 files."
    menu = ("(m => { if (!m.dataset.mapReady) return ''; if (!window.__o) { window.__o = 1; document.querySelector('#ai-open').click();"
            " const i = document.querySelector('.ai-input'); i.value = '/f'; i.dispatchEvent(new Event('input')); return ''; }"
            " return [...document.querySelectorAll('.ai-slash-item')].map(b => b.innerText.split('\\n')[0]).join(' | '); })(document.querySelector('#map'))")
    assert "/filesyours" in poll(ai_server, "", menu, profile).replace(" ", "")


@needs_node
def test_loose_file_names_resolve_and_a_repeated_call_is_told_to_answer(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({steps: [...document.querySelectorAll('.ai-step')].map(s => s.textContent),"
            " headline: document.querySelector('.ans-headline')?.innerText}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:Please loop on the comparison", expr, tmp_path / "p"))
    assert out["headline"] == "6 changes." and len(out["steps"]) == 2 and not any("retried" in s for s in out["steps"])


@needs_node
def test_the_exact_figures_come_from_the_call_that_answers_the_question_not_the_last_one(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && document.querySelector('.ans-evidence summary')?.innerText)(document.querySelector('#map'))")
    out = poll(ai_server, "ai:Compare the two El Paso copies, then wander off", expr, tmp_path / "p")
    assert "changes between" in out and "by how many inputs" not in out  # the comparison, not the biggest totals it called after


@needs_node
def test_a_comparison_s_exact_figures_say_which_copy_was_saved_last(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && (document.querySelector('.ans-evidence .newer-note')?.innerText || 'none'))(document.querySelector('#map'))")
    out = poll(ai_server, "ai:Compare the two El Paso copies, then wander off", expr, tmp_path / "p")
    assert out.startswith("El Paso Window Rock, copy B was saved last, on 12 Feb 2002")  # from the files, whatever the model wrote


@needs_node
def test_a_finding_does_not_repeat_the_cells_its_sentence_already_names(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({inline: [...document.querySelectorAll('.finding p .cell-chip')].map(c => c.textContent),"
            " row: [...document.querySelectorAll('.finding-cells .cell-chip')].map(c => c.textContent)}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:Name them twice", expr, tmp_path / "p"))
    assert out["inline"] == ["El Paso AL32", "El Paso BN32"]
    assert out["row"] == ["El Paso AN32"]  # only the cell the sentence didn't name


@needs_node
def test_a_model_that_never_answers_is_shown_as_stopped_not_as_a_conclusion(ai_server, tmp_path):
    expr = ("(() => { const t = document.querySelector('.ai-msg.bot[data-state=stopped]'); return t && JSON.stringify({"
            " text: t.querySelector('.ai-stopped').innerText, conclusion: !!t.querySelector('.ans-conclusion'),"
            " evidence: !!t.querySelector('.ans-evidence')}); })()")
    out = json.loads(poll(ai_server, "ai:Please never answer", expr, tmp_path / "p"))
    assert "couldn't finish this one" in out["text"] and out["conclusion"] is False and out["evidence"] is True


@needs_node
def test_bare_addresses_from_the_tool_become_chips_and_quotes_are_dropped(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({cells: [...document.querySelectorAll('.finding-cells .cell-chip')].map(c => c.textContent),"
            " headline: document.querySelector('.ans-headline').innerText}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:Show me the bare moves", expr, tmp_path / "p"))
    assert out["cells"] == ["El Paso AP17", "El Paso BR17"]
    assert out["headline"] == "It moved El Paso AL32 along."  # no stray quote marks around the chip


@needs_node
def test_a_first_question_asked_again_comes_from_the_cache_until_the_graph_changes(ai_server, tmp_path):
    profile = tmp_path / "p"
    done = "(m => m.dataset.aiTurns === '1' && (document.querySelector('.ai-msg.bot').dataset.cached || 'fresh'))(document.querySelector('#map'))"
    assert poll(ai_server, "ai:How many files are there?", done, profile) == "fresh"
    calls = ScriptedModel.calls
    label = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({cached: !!document.querySelector('.ai-msg.bot').dataset.cached,"
             " label: document.querySelector('.ai-trace-label').textContent, headline: document.querySelector('.ans-headline').innerText}))(document.querySelector('#map'))")
    again = json.loads(poll(ai_server, "ai:how many  files are there?", label, profile))  # same question, other spacing and case
    assert again["cached"] and again["label"].startswith("Saved answer · from") and again["headline"] == "There are 4 files."
    assert ScriptedModel.calls == calls  # the model was not asked at all
    assert poll(ai_server, "book:el-paso-a,lock:L20,ai:How many files are there?", done, profile) == "fresh"  # a lock changes the graph
    assert ScriptedModel.calls > calls


@needs_node
def test_line_item_vectors_are_kept_for_the_next_visit(server, tmp_path):
    profile = tmp_path / "p"
    ready = "(m => m.dataset.search === 'ready' && (m.dataset.vectorsRestored || '0'))(document.querySelector('#map'))"
    assert poll(server, "", ready, profile) == "0"
    assert poll(server, "", ready, profile) == "181"


@needs_node
def test_emptying_the_value_and_pressing_enter_puts_the_sheet_back(server, tmp_path):
    # Empty the "Try a different value" box and press Enter: the preview goes, the sheet shows the real
    # numbers again, and the URL drops the try so a refresh doesn't bring it back.
    act = f"""(() => {{
      if (!({READY})) return '';
      if (!window.__emptied) {{
        const f = document.querySelector('.trial-form');
        if (!f || !document.querySelector('.sheet-cell[data-preview]')) return '';
        window.__emptied = Date.now(); f.querySelector('input').value = ''; f.requestSubmit(); return '';
      }}
      if (Date.now() - window.__emptied < 1500) return '';
      return [document.querySelectorAll('.sheet-cell[data-preview]').length,
              document.querySelector('.sheet-cell[data-addr="G20"]').textContent.trim(),
              decodeURIComponent(location.search).includes('try:') ? 'try in url' : 'url clean'].join('|');
    }})()"""
    out = poll(server, "book:el-paso-a,view:sheet,select:G14,try:G14=20", act, tmp_path / "p", secs=60)
    assert out == "0|15.7|url clean"
