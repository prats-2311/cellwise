"""Living records: answers name their version, decisions notice upstream changes, overrides link to
what they overrode, and changes made outside Cellwise are recorded."""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise import api, mcp_server
from cellwise.graph import Store
from cellwise.ingest import load_any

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


def edit_source(src, **changes):
    """Edit cells in a cells.json in place: addr -> {"value": v} and/or {"formula": f}."""
    d = json.loads(src.read_text())
    for addr, change in changes.items():
        next(c for c in d["cells"] if c["addr"] == addr).update(change)
    src.write_text(json.dumps(d, indent=2))


def sheet(cells, name="t"):
    return {"workbook": {"name": f"{name}.xlsx", "source_sha256": name, "sheets": ["S"]},
            "cells": [{"sheet": "S", "addr": a, "formula": f, "value": v} for a, f, v in cells]}


V1 = sheet([("A1", None, "Item"), ("B1", None, "Cost"), ("A2", None, "Pipeline"), ("B2", "C2*1.1", 110),
            ("C2", None, 100), ("A3", None, "Total"), ("B3", "SUM(B2:B2)", 110)])
V2_ROW_INSERTED = sheet([("A1", None, "Item"), ("B1", None, "Cost"), ("A2", None, "Permits"), ("B2", None, 50),
                         ("A3", None, "Pipeline"), ("B3", "C3*1.1", 110), ("C3", None, 100),
                         ("A4", None, "Total"), ("B4", "SUM(B2:B3)", 160)])


def test_every_answer_says_which_version_it_came_from(wb):
    s, src = wb
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    for payload in (api.impact(s, "L14"), api.risks(s), api.decisions(s), api.history(s),
                    api.simulate(s, "I29", value=0.4)):
        assert payload["graph"]["workbook_sha"] == sha and payload["graph"]["built_at"]
    edit_source(src, I30={"value": 0.5})
    assert api.impact(s, "L14")["graph"]["workbook_sha"] == hashlib.sha256(src.read_bytes()).hexdigest()


def test_agent_answers_are_bounded(tmp_path):
    cells = [("A1", None, 1)] + [(f"B{i}", f"A1*{i}", i) for i in range(1, 61)]
    src = tmp_path / "wide.cells.json"
    src.write_text(json.dumps(sheet(cells, "wide")))
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        full, cut = api.impact(s, "A1"), api.impact(s, "A1", limit=50)
    assert len(full["totals"]) == 60 and full["truncated"] is False and full["total_count"] == 60
    assert len(cut["totals"]) == 50 and cut["truncated"] is True and cut["total_count"] == 60
    assert mcp_server.IMPACT_LIMIT == 50 and mcp_server.RISKS_LIMIT == 25


def test_risk_lists_are_bounded_but_counts_are_not(tmp_path):
    src = tmp_path / "smells.cells.json"
    shutil.copy(FIXTURE, src)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        p = api.risks(s, limit=2)
    assert p["counts"] == {"input_ignored": 5, "hardcoded_on_path": 15, "inconsistent_formula": 2, "near_miss_number": 1, "range_stops_short": 0}
    per_kind = {}
    for r in p["risks"]:
        per_kind[r["kind"]] = per_kind.get(r["kind"], 0) + 1
    assert per_kind == {"input_ignored": 2, "hardcoded_on_path": 2, "inconsistent_formula": 2, "near_miss_number": 1}
    assert p["truncated"] == {"input_ignored": 3, "hardcoded_on_path": 13}


def test_an_override_is_linked_to_the_decision_it_overrode(wb):
    s, _ = wb
    d = s.decide(f"{S}!L29", "intentional", "30% range agreed")
    s.apply(f"{S}!L29", formula="L27*(1+I29)", override_reason="finance agreed")
    s.apply(f"{S}!L14", formula="I14*28000*1.15*G14")
    first, second = s.edits()
    assert first["overrode"] == d["id"] and second["overrode"] is None


def test_acknowledged_problems_leave_the_open_count(wb):
    s, _ = wb
    assert api.risks(s)["open"]["input_ignored"] == 2
    s.decide(f"{S}!I29", "intentional", "kept as a note for finance")
    s.decide(f"{S}!I30", "accidental", "should feed L30")
    p = api.risks(s)
    assert p["counts"]["input_ignored"] == 2
    assert p["open"]["input_ignored"] == 1 and p["acknowledged"]["input_ignored"] == 1
    status = {r["cell"].split("!")[1]: r["status"] for r in p["risks"] if r["kind"] == "input_ignored"}
    assert status == {"I29": "acknowledged", "I30": "open"}


def test_an_upstream_change_sends_a_decision_back_for_review(wb):
    s, src = wb
    s.decide(f"{S}!N32", "intentional", "cost range signed off")
    edit_source(src, I14={"value": 30})
    assert s.ensure_fresh() == "reloaded"
    d = s.decision_for(f"{S}!N32")
    assert d["status"] == "needs_re_review" and d["reason"] == "upstream_changed"
    assert d["changed_upstream"] == [f"{S}!I14"]


def test_an_unrelated_change_keeps_the_decision_current(wb):
    s, src = wb
    s.decide(f"{S}!N32", "intentional", "cost range signed off")
    edit_source(src, I30={"value": 0.5})
    s.ensure_fresh()
    d = s.decision_for(f"{S}!N32")
    assert d["status"] == "current" and d["reason"] is None and d["changed_upstream"] == []


def test_its_own_formula_changing_wins_over_upstream(wb):
    s, src = wb
    s.decide(f"{S}!L29", "intentional", "30% range agreed")
    edit_source(src, L29={"formula": "L27*1.35"}, I14={"value": 30})
    s.ensure_fresh()
    d = s.decision_for(f"{S}!L29")
    assert d["status"] == "needs_re_review" and d["reason"] == "formula_changed"


def test_an_inserted_row_is_not_an_upstream_change(tmp_path):
    src = tmp_path / "t.cells.json"
    src.write_text(json.dumps(V1))
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        s.decide("S!B2", "intentional", "keep the 10% markup")
        src.write_text(json.dumps(V2_ROW_INSERTED))
        s.ensure_fresh()
        d = s.decision_for("S!B3")
    assert d["status"] == "current" and d["reason"] is None


def test_changes_made_outside_cellwise_are_recorded(wb):
    s, src = wb
    edit_source(src, I14={"value": 30}, N32={"value": 99})  # as if Excel recalculated N32
    s.ensure_fresh()
    (cs,) = api.history(s)["changes"]
    assert cs["by"] == "outside Cellwise" and cs["cells_changed"] == 1
    assert [(c["cell"], c["before_value"], c["after_value"]) for c in cs["cells"]] == [(f"{S}!I14", 24.0, 30.0)]
    assert [(t["key"], round(t["before"]), t["after"]) for t in cs["totals"]] == [(f"{S}!N32", 24_832_154, 99)]
    s.apply(f"{S}!L14", formula="I14*28000*1.15*G14")  # our own edit is an Edit, never a Change
    h = api.history(s)
    assert len(h["changes"]) == 1 and len(h["edits"]) == 1
    assert h["changes"][0]["tseq"] < h["edits"][0]["tseq"]


def test_an_inserted_row_is_not_reported_as_a_wall_of_changes(tmp_path):
    src = tmp_path / "t.cells.json"
    src.write_text(json.dumps(V1))
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        src.write_text(json.dumps(V2_ROW_INSERTED))
        s.ensure_fresh()
        (cs,) = api.history(s)["changes"]
    changed = [c["cell"] for c in cs["cells"]]
    assert "S!B3" not in changed  # the pipeline formula moved down a row; it didn't change
    assert "S!B4" in changed and len(changed) <= 3 and cs["cells_added"] >= 2


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_history_cli_is_one_timeline(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = str(tmp_path / "store")
    assert cw("load", str(src), "--store", store)[0] == 0
    edit_source(src, I29={"value": 0.4})
    assert cw("apply", "L14", "--formula", "I14*28000*1.15*G14", "--store", store)[0] == 0
    code, out, _ = cw("history", "--store", store)
    assert code == 0 and "outside Cellwise" in out
    assert out.index("I29") < out.index("L14")  # oldest first: the outside change, then the apply


def test_the_agent_tools_really_apply_the_caps(tmp_path):
    from test_mcp import Client  # the raw JSON-RPC client from the MCP tests
    cells = [("A1", None, 1)] + [(f"B{i}", f"A1*{i}", i) for i in range(1, 61)]
    src = tmp_path / "wide.cells.json"
    src.write_text(json.dumps(sheet(cells, "wide")))
    store = tmp_path / "store"
    assert cw("load", str(src), "--store", str(store))[0] == 0
    c = Client(store)
    try:
        c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "0"}})
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        err, out = c.tool("impact", cell="A1")
        assert not err and len(out["totals"]) == 50 and out["truncated"] is True and out["total_count"] == 60
        err, out = c.tool("problems")
        assert not err and out["truncated"] == {"hardcoded_on_path": 34}  # B1 = A1*1 has only the trivial 1
    finally:
        c.close()
