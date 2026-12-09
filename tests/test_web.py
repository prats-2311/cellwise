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
    assert "937" in dom and "On your map" in dom  # the summary card


@needs_browser
def test_the_schema_tab_draws_every_kind_of_node_live_from_relate(server, tmp_path):
    dom = render(f"{server}/graph.html#schema", tmp_path)
    assert 'data-map-ready="true"' in dom and 'data-tab="schema"' in dom
    for label in ("Workbook", "Sheet", "Cell", "Item"):
        assert f'data-label="{label}"' in dom, label
    assert "FEEDS 503" in dom and "(:Cell)-[:FEEDS]-&gt;(:Cell)" in dom  # the link, and the detail panel for Cell


@needs_browser
def test_the_status_tab_lists_every_file_and_the_engines(server, tmp_path):
    dom = render(f"{server}/graph.html#status", tmp_path)
    assert 'data-tab="status"' in dom and dom.count('<tr data-book=') == 4
    assert "Relate graph in this tab" in dom and "Saved store" in dom and "Vector index" in dom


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
    env = {**os.environ, **({"EXTRA_CHROME_ARGS": json.dumps(["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])} if offline else {})}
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
def test_cryptic_labels_are_explained_in_plain_words(server, tmp_path):
    dom = map_dom(server, tmp_path, "book:el-paso-a,select:L14")
    assert "Sta. = station" in dom and "estimated cost" in dom  # hover text on the map, and the cell pane
    assert 'class="plain"' in dom


class ScriptedModel(http.server.BaseHTTPRequestHandler):
    """A stand-in for LM Studio: one read query, one map highlight, then the answer."""
    seen_tools = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._send({"data": [{"id": "qwen/qwen3.6-35b-a3b"}, {"id": "text-embedding-nomic"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ScriptedModel.seen_tools = [t["function"]["name"] for t in body.get("tools", [])]
        done = sum(1 for m in body["messages"] if m["role"] == "tool")
        call = lambda name, args: {"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{done}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        asked = body["messages"][-1 - 2 * done]["content"] if done else body["messages"][-1]["content"]
        if done == 0 and "DELETE" in asked:
            msg = call("read_cypher", {"query": "MATCH (c:Cell) DETACH DELETE c"})
        elif done == 1 and "DELETE" in json.dumps(body["messages"]):
            msg = {"role": "assistant", "content": "I can only read the graph."}
        elif done == 0:
            msg = call("read_cypher", {"query": "MATCH (w:Workbook) RETURN count(w) AS files"})
        elif done == 1:
            msg = call("show_on_map", {"cells": ["sun-devil::Downstream of Station #2!L46"]})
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
    assert out["answer"] == "There are 4 files. The biggest total is Sun Devil L46."  # thinking dropped, bold rendered
    assert out["view"] == "flow" and out["lit"] == "true"
    assert {"read_cypher", "show_on_map", "shared_line_items", "compare_files", "what_feeds", "what_it_moves"} <= set(ScriptedModel.seen_tools)


@needs_node
def test_the_local_ai_cannot_write_to_the_graph(ai_server, tmp_path):
    expr = ("(m => m.dataset.aiTurns === '1' && JSON.stringify({step: document.querySelector('.ai-step').textContent + document.querySelector('.ai-step').title,"
            " cells: document.querySelector('.map-summary .sum-big b').textContent}))(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:Please DELETE everything", expr, tmp_path / "p"))
    assert "retried" in out["step"] and out["cells"] == "937"


@needs_node
def test_typing_a_slash_lists_the_commands_and_new_clears_the_chat(ai_server, tmp_path):
    expr = ("(m => { if (m.dataset.aiTurns !== '1') return ''; const i = document.querySelector('.ai-input');"
            " if (!window.__t) { window.__t = 1; i.value = '/'; i.dispatchEvent(new Event('input')); return ''; }"
            " if (window.__t === 1) { window.__t = 2; window.__menu = [...document.querySelectorAll('.ai-slash-item b')].map(b => b.textContent).join(' ');"
            " i.value = '/new'; i.dispatchEvent(new Event('input')); i.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'})); return ''; }"
            " return JSON.stringify({menu: window.__menu, msgs: document.querySelectorAll('.ai-msg').length,"
            " empty: !document.querySelector('.ai-empty').hidden}); })(document.querySelector('#map'))")
    out = json.loads(poll(ai_server, "ai:How many files are there?", expr, tmp_path / "p"))
    assert out == {"menu": "/new /explain /compare /search", "msgs": 0, "empty": True}
