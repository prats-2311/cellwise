"""Coherence: one journey (Find, Understand, Try, Decide, Apply, Prove) and one vocabulary everywhere."""
import functools
import http.server
import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
STEPS = ["Find", "Understand", "Try", "Decide", "Apply", "Prove"]
BANNED = re.compile(r"\b(smells?|hard-?coded|risks?|findings?)\b", re.IGNORECASE)
GROUPS = {"Find": ["problems", "audit", "checks"], "Understand": ["impact", "drivers", "report"],
          "Try": ["simulate"], "Decide": ["decide", "decisions"], "Apply": ["apply"], "Prove": ["history", "cypher"]}
TOOL_STEP = {"problems": "Find", "impact": "Understand", "drivers": "Understand", "report": "Understand",
             "simulate_edit": "Try", "decide": "Decide", "apply_edit": "Apply", "checked_cypher": "Prove"}


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def readable(text):
    return re.sub(r"vault/Smell\S*", "", text)


@pytest.fixture()
def store(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    s = str(tmp_path / "store")
    assert cw("load", str(src), "--store", s)[0] == 0
    return s


def test_help_is_the_journey():
    code, out, _ = cw("--help")
    assert code == 0
    heads = [out.index(f"{i}. {step}") for i, step in enumerate(STEPS, 1)]
    tools_at = out.index("Setup and tools")
    assert heads == sorted(heads) and heads[-1] < tools_at
    bounds = heads + [tools_at]
    for i, step in enumerate(STEPS):
        section = out[bounds[i]:bounds[i + 1]]
        for cmd in GROUPS[step]:
            assert re.search(rf"^\s+{cmd}\b", section, re.MULTILINE), (step, cmd)
    for cmd in ("demo", "reset-demo", "doctor", "load", "web", "export-web", "mcp"):
        assert re.search(rf"^\s+{cmd}\b", out[tools_at:], re.MULTILINE), cmd
    assert not BANNED.search(out), BANNED.search(out)


def test_old_names_still_work(store):
    new, old = cw("problems", "--store", store, "--json"), cw("risks", "--store", store, "--json")
    assert new[0] == old[0] == 0 and json.loads(new[1])["counts"] == json.loads(old[1])["counts"]
    assert cw("checks", "--json")[1] == cw("smells", "--json")[1]


def test_people_read_one_vocabulary(store):
    for args in (("demo",), ("problems", "--store", store), ("report", "--total", "N32", "--store", store),
                 ("drivers", "N32", "--store", store), ("checks",)):
        code, out, err = cw(*args)
        assert code == 0, err
        hit = BANNED.search(readable(out))
        assert hit is None, (args, hit and hit.group(0))


def test_agent_tools_follow_the_journey(store):
    from test_mcp import Client
    c = Client(store)
    try:
        c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "0"}})
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = c.request("tools/list")["result"]["tools"]
        assert sorted(t["name"] for t in tools) == sorted(TOOL_STEP)
        for t in tools:
            step = TOOL_STEP[t["name"]]
            assert t["description"].startswith(f"Step {STEPS.index(step) + 1} · {step}"), t["name"]
            assert not BANNED.search(readable(t["description"]).replace("read_cypher", "")), t["name"]
        err, out = c.tool("problems")
        assert not err and out["counts"]["input_ignored"] == 2
    finally:
        c.close()


from test_web import chrome, online, render  # noqa: E402

needs_browser = pytest.mark.skipif(chrome() is None or not online(), reason="needs Chrome and jsDelivr")


@pytest.fixture()
def served():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(WEB))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    created = []
    yield f"http://127.0.0.1:{httpd.server_address[1]}", created
    httpd.shutdown()
    for p in created:
        p.unlink(missing_ok=True)


def text_of(dom):
    dom = re.sub(r"<(script|style)\b.*?</\1>", " ", dom, flags=re.DOTALL)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", dom))


@needs_browser
def test_the_page_tells_the_same_journey(served, tmp_path):
    url, _ = served
    dom = render(f"{url}/?cell=L14", tmp_path)
    assert 'data-ready="true"' in dom
    text = text_of(dom)
    assert not BANNED.search(readable(text)), BANNED.search(readable(text))
    start = text.find("What an agent gets from Cellwise")  # the steps list; "Try it" also names the sample budget
    pos = [text.find(step, start) for step in STEPS]
    assert start != -1 and -1 not in pos and pos == sorted(pos)
    assert dom.count('data-step-covered="true"') == 2


@needs_browser
def test_a_workbook_without_formulas_says_so_and_ids_are_shown_as_typed(served, tmp_path):
    url, created = served
    data = WEB / "data" / "_test_no_formulas.cells.json"
    created.append(data)
    data.write_text(json.dumps({"workbook": {"name": "ids.xlsx", "source_sha256": "i", "sheets": ["S"]},
                                "cells": [{"sheet": "S", "addr": "A1", "formula": None, "value": "Customer Id"},
                                          {"sheet": "S", "addr": "A2", "formula": None, "value": 5220086958}]}))
    dom = render(f"{url}/?file=data/_test_no_formulas.cells.json", tmp_path)
    assert 'data-ready="true"' in dom and 'data-empty="no-formulas"' in dom and "no formulas" in dom.lower()
    assert "5220086958" in dom and "5,220,086,958" not in dom
    example = render(f"{url}/?cell=L14", tmp_path / "again")
    assert "11,605,440" in example  # numbers that formulas use keep their separators
