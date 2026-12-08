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
    assert 'data-replay-ready="true"' in dom and 'data-try-ready="true"' in dom
    for f in ("index.html", "app.js", "replay.js", "try.js", "parse.js", "style.css"):
        text = (WEB / f).read_text()
        assert "https://cdn" not in text and "fonts.googleapis" not in text, f


# The guided "try it" budget: a sample budget built into Relate in the tab. `?try=` scripts the clicks.
def try_dom(server, tmp_path, script):
    dom = render(f"{server}/?try={script}", tmp_path)
    assert 'data-try-ready="true"' in dom, dom[-1500:]
    return dom


def row(dom, key):
    import re
    m = re.search(rf'<tr[^>]*data-key="{key}"[^>]*>.*?</tr>', dom, re.S)
    assert m, key
    return m.group(0)


@needs_browser
def test_clicking_a_line_lights_every_total_it_moves(server, tmp_path):
    dom = try_dom(server, tmp_path, "select:pipe")
    for k in ("sub", "cont", "total"):
        assert 'data-on-path="true"' in row(dom, k), k
    assert 'data-on-path="true"' not in row(dom, "meter")
    assert 'data-step-done="1"' in dom


@needs_browser
def test_a_safe_request_is_previewed_then_made(server, tmp_path):
    dom = try_dom(server, tmp_path, "ask:pipe10")
    assert 'data-outcome="applied"' in dom and "19,910,000" in row(dom, "total")
    assert "18,590,000 → 19,910,000" in dom  # the preview, before the write


@needs_browser
def test_a_locked_figure_is_refused_with_the_reason_and_nothing_changes(server, tmp_path):
    dom = try_dom(server, tmp_path, "lock:rate,ask:rate15")
    assert 'data-outcome="blocked"' in dom and "Agreed with finance" in dom
    assert "18,590,000" in row(dom, "total") and "10%" in row(dom, "rate")
    assert 'data-locked="true"' in row(dom, "rate") and 'data-decisions="1"' in dom
    assert "19,435,000" in dom  # what an AI editing the file would have made the total


@needs_browser
def test_without_a_lock_the_same_request_goes_through(server, tmp_path):
    dom = try_dom(server, tmp_path, "ask:rate15")
    assert 'data-outcome="applied"' in dom and "19,435,000" in row(dom, "total")
