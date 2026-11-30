"""drivers: which assumptions decide a total. Suggested fixes: each fixable problem comes with its edit."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise import api
from cellwise.graph import Store
from cellwise.ingest import load_any
from cellwise.refs import literal_spans, parse_formula, replace_literal

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
FIXTURE = ROOT / "tests" / "fixtures" / "smells.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture()
def wb(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    s = Store(tmp_path / "store")
    s.__enter__()
    s.load(load_any(src), source=src)
    yield s, src
    s.close()


def open_doc(tmp_path, cells, name="t"):
    src = tmp_path / f"{name}.cells.json"
    src.write_text(json.dumps({"workbook": {"name": f"{name}.xlsx", "source_sha256": name, "sheets": ["S"]},
                               "cells": [{"sheet": "S", "addr": a, "formula": f, "value": v} for a, f, v in cells]}))
    s = Store(tmp_path / f"{name}-store")
    s.__enter__()
    s.load(load_any(src), source=src)
    return s


def test_replacing_a_typed_in_number_keeps_everything_else():
    assert replace_literal("I14*28000*1.1*G14", 1, 1.21) == "I14*28000*1.21*G14"
    assert replace_literal("L27*1.3", 0, "(1+I29)") == "L27*(1+I29)"
    f = 'IF(A1="x 1+2",B1*1.5,0)+ROUND(C1*2.25,2)'
    spans = literal_spans(f)
    assert [float(f[a:b]) for a, b in spans] == parse_formula(f, "S", {"S"}).literals == [1.5, 2.25]


def test_drivers_rank_what_decides_cost_range(wb):
    s, _ = wb
    d = api.drivers(s, "N32")
    top = [(a["kind"], a["cell"].split("!")[1], a["index"]) for a in d["assumptions"][:3]]
    assert top == [("typed", "L29", 0), ("input", "G14", None), ("input", "I14", None)]
    first = d["assumptions"][0]
    assert first["number"] == 1.3
    assert first["up"] == pytest.approx(2_483_215, abs=1) and first["down"] == pytest.approx(-2_483_215, abs=1)
    assert d["count"] == 14 and d["truncated"] is False and d["step"] == 0.1
    typed = {(a["cell"].split("!")[1], a["index"]): a["up"] for a in d["assumptions"] if a["kind"] == "typed"}
    assert typed[("L25", 0)] == pytest.approx(575_398, abs=1)
    assert typed[("L14", 0)] == pytest.approx(1_963_733, abs=1)


def test_drivers_change_nothing(wb):
    s, src = wb
    before = (src.read_bytes(), s.cell(f"{S}!N32")["value"])
    api.drivers(s, "N32")
    assert (src.read_bytes(), s.cell(f"{S}!N32")["value"]) == before and s.edits() == []


def test_a_total_with_its_own_typed_number(tmp_path):
    s = open_doc(tmp_path, [("A1", None, 10), ("B1", "A1*1.5", 15)])
    try:
        d = api.drivers(s, "B1")
    finally:
        s.close()
    got = {(a["kind"], a["cell"]): a["up"] for a in d["assumptions"]}
    assert got == {("input", "S!A1"): pytest.approx(1.5), ("typed", "S!B1"): pytest.approx(1.5)}


def test_drivers_are_capped(tmp_path):
    s = open_doc(tmp_path, [(f"A{i}", None, i) for i in range(1, 61)] + [("B1", "SUM(A1:A60)", 1830)])
    try:
        d = api.drivers(s, "B1", limit=10)
    finally:
        s.close()
    assert d["count"] == 60 and len(d["assumptions"]) == 10 and d["truncated"] is True


def test_ignored_inputs_come_with_their_fix(wb):
    s, _ = wb
    p = api.risks(s)
    by_cell = {r["cell"].split("!")[1]: r for r in p["risks"] if r["kind"] == "input_ignored"}
    fix = by_cell["I29"]["fix"]
    assert fix["cell"] == f"{S}!L29" and fix["formula"] == "L27*(1+I29)"
    assert fix["command"] == 'cellwise apply L29 --formula "L27*(1+I29)"'
    assert f"{S}!I29" in fix["preview"]["new_inputs"]
    assert [round(t["delta"]) for t in fix["preview"]["totals"] if t["key"].endswith("!N32")] == [0]
    assert by_cell["I30"]["fix"]["formula"] == "L27*(1-I30)"
    assert all(r["fix"] is None for r in p["risks"] if r["kind"] == "hardcoded_on_path")
    s.apply(fix["cell"], formula=fix["formula"])  # taking the suggestion clears the problem
    assert [r["cell"].split("!")[1] for r in api.risks(s)["risks"] if r["kind"] == "input_ignored"] == ["I30"]


def test_a_near_miss_comes_with_its_fix(tmp_path):
    src = tmp_path / "smells.cells.json"
    shutil.copy(FIXTURE, src)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        p = api.risks(s)
    (nm,) = [r for r in p["risks"] if r["kind"] == "near_miss_number"]
    assert nm["fix"]["formula"] == "J9*0.5995" and nm["fix"]["preview"]["value"]["after"] == pytest.approx(599.5)
    assert all(r["fix"] is None for r in p["risks"] if r["kind"] in ("inconsistent_formula", "hardcoded_on_path"))


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_cli_drivers_and_fix_lines(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = str(tmp_path / "store")
    assert cw("load", str(src), "--store", store)[0] == 0
    code, out, _ = cw("drivers", "N32", "--store", store)
    assert code == 0 and "1. L29 typed-in 1.3" in out and "±2,483,215" in out
    assert "of the top 5 are typed into formulas" in out
    code, out, _ = cw("risks", "--store", store)
    assert code == 0 and 'fix: cellwise apply L29 --formula "L27*(1+I29)"' in out
    code, out, _ = cw("drivers", "ZZ999", "--store", store, "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "unknown_cell"


def test_agents_get_the_drivers_tool(tmp_path):
    from test_mcp import Client
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = tmp_path / "store"
    cw("load", str(src), "--store", str(store))
    c = Client(store)
    try:
        c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "0"}})
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        names = sorted(t["name"] for t in c.request("tools/list")["result"]["tools"])
        assert names == ["apply_edit", "checked_cypher", "decide", "drivers", "impact", "problems", "report", "simulate_edit"]
        err, out = c.tool("drivers", total="N32")
        assert not err and out["assumptions"][0]["cell"].endswith("!L29")
    finally:
        c.close()


def test_inputs_are_moved_both_ways(wb):
    s, _ = wb
    g14 = next(a for a in api.drivers(s, "N32")["assumptions"] if a["cell"] == f"{S}!G14")
    assert g14["up"] == pytest.approx(2_320_776, abs=1) and g14["down"] == pytest.approx(-2_320_776, abs=1)
