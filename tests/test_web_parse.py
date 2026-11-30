"""Browser parity: web/parse.js builds the same graph Python builds, and a dropped file works end to end."""
import functools
import http.server
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
NODE = shutil.which("node")
XLS = ROOT / "data" / "enron-sample" / "el-paso-window-rock-2001.xls"

needs_node = pytest.mark.skipif(NODE is None or not (ROOT / "node_modules" / "xlsx").exists(),
                                reason="needs node and node_modules/xlsx")


def js_build(path):
    p = subprocess.run([NODE, str(ROOT / "tests" / "js" / "build_graph.mjs"), str(path)],
                       capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def py_build(path, tmp_path):
    out = tmp_path / "py.json"
    p = subprocess.run([sys.executable, "-m", "cellwise", "export-web", str(path), "--out", str(out)],
                       capture_output=True, text=True, cwd=ROOT)
    assert p.returncode == 0, p.stderr
    return json.loads(out.read_text())


FIELDS = ("key", "sheet", "addr", "row", "col", "formula", "num", "text", "lits", "sig", "msig", "row_label", "col_label")


def assert_same(js, py):
    assert [c["key"] for c in js["cells"]] == [c["key"] for c in py["cells"]]
    for jc, pc in zip(js["cells"], py["cells"]):
        for f in FIELDS:
            assert jc[f] == pc[f], (pc["key"], f, jc[f], pc[f])
    assert js["edges"] == py["edges"]


@needs_node
@pytest.mark.parametrize("src", ["cellwise/examples/el-paso.cells.json", "tests/fixtures/smells.cells.json"])
def test_javascript_builds_the_same_graph_as_python(src, tmp_path):
    assert_same(js_build(ROOT / src), py_build(ROOT / src, tmp_path))


ZOO = [  # (addr, formula): references, ranges, sheets, functions, strings and literals in awkward places
    ("B2", "A1+$A$1+A$1+$A1"), ("C3", "SUM(A1:B2)*1.05"), ("D4", "'Other Sheet'!B5*2+Other!C1"),
    ("E5", "LOG10(A1)+ATAN2(B1,C1)"), ("F6", 'IF(A1="B2 1+2",B1*1.5,0)'), ("G7", "ROUND(C1*2.25,2)-0.5"),
    ("H8", "A1^2+3^B1"), ("I9", "-A1*-0.0001"), ("J10", "A1*1e-05"), ("K11", "SUM(A1:A6000)"),
    ("L12", "[1]Ext!A1+A1"), ("M13", "A1/24*60"), ("AA27", "Z26*0.5995"),
]


@needs_node
def test_awkward_formulas_parse_the_same(tmp_path):
    cells = [{"sheet": "S", "addr": a, "formula": f, "value": None} for a, f in ZOO]
    cells += [{"sheet": "S", "addr": "A1", "formula": None, "value": 24.0},
              {"sheet": "S", "addr": "B1", "formula": None, "value": 1e-05},
              {"sheet": "S", "addr": "C1", "formula": None, "value": 1e16},
              {"sheet": "S", "addr": "A3", "formula": None, "value": "Ünïcode label"},
              {"sheet": "Other Sheet", "addr": "B5", "formula": None, "value": 0.1 + 0.2},
              {"sheet": "Other", "addr": "C1", "formula": None, "value": -0.0}]
    src = tmp_path / "zoo.cells.json"
    src.write_text(json.dumps({"workbook": {"name": "zoo.xlsx", "source_sha256": "z",
                                            "sheets": ["S", "Other Sheet", "Other"]}, "cells": cells}))
    assert_same(js_build(src), py_build(src, tmp_path))


@needs_node
def test_the_real_xls_through_sheetjs_matches_the_committed_example(tmp_path):
    js = js_build(XLS)
    py = py_build(ROOT / "cellwise" / "examples" / "el-paso.cells.json", tmp_path)
    assert len(js["cells"]) == 71 and len(js["edges"]) == 32
    assert_same(js, py)


from test_web import chrome, online, render  # noqa: E402  (reuse W1's headless-browser helpers)

needs_browser = pytest.mark.skipif(chrome() is None or not online(), reason="needs Chrome and jsDelivr")


@pytest.fixture()
def served_xls():
    target = WEB / "data" / "_test_dropped.xls"
    shutil.copy(XLS, target)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(WEB))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    target.unlink()


@needs_browser
def test_a_dropped_workbook_is_read_in_the_tab(served_xls, tmp_path):
    dom = render(f"{served_xls}/?file=data/_test_dropped.xls&cell=L14", tmp_path)
    assert 'data-ready="true"' in dom and 'data-source="file"' in dom, dom[-1500:]
    assert "el-paso-window-rock-2001.xls" in dom or "_test_dropped.xls" in dom
    assert "71 cells" in dom and "32 links" in dom and "Nothing is uploaded" in dom
    assert 'data-total="N32"' in dom and "24,832,154" in dom
    assert dom.count('data-kind="input_ignored"') >= 2


@needs_browser
def test_a_remote_file_url_is_refused(served_xls, tmp_path):
    dom = render(f"{served_xls}/?file=https://example.com/x.xlsx", tmp_path)
    assert "data-error=" in dom or "Couldn't read this file" in dom


@needs_node
def test_label_rules_match_python(tmp_path):
    """A label has 2+ characters and at least one letter, in any alphabet."""
    cells = [{"sheet": "S", "addr": "A1", "formula": None, "value": 10},
             {"sheet": "S", "addr": "A5", "formula": None, "value": "x"},        # 1 character: not a label
             {"sheet": "S", "addr": "B5", "formula": "A1*2", "value": None},
             {"sheet": "S", "addr": "A6", "formula": None, "value": "Ωμέγα"},   # letters, but none of them ASCII
             {"sheet": "S", "addr": "B6", "formula": "A1*3", "value": None},
             {"sheet": "S", "addr": "A7", "formula": None, "value": "12"},       # no letter: not a label
             {"sheet": "S", "addr": "B7", "formula": "A1*4", "value": None}]
    src = tmp_path / "labels.cells.json"
    src.write_text(json.dumps({"workbook": {"name": "l.xlsx", "source_sha256": "l", "sheets": ["S"]}, "cells": cells}))
    js, py = js_build(src), py_build(src, tmp_path)
    labels = {c["addr"]: c["row_label"] for c in py["cells"] if c["addr"] in ("B5", "B6", "B7")}
    assert labels == {"B5": None, "B6": "Ωμέγα", "B7": None}
    assert_same(js, py)
