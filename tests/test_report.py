"""cellwise report: a total explains where it comes from, what's assumed, who approved it, and what changed."""
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise import api
from cellwise.graph import Store
from cellwise.ingest import load_any

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture()
def wb(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    s = Store(tmp_path / "store")
    s.__enter__()
    s.load(load_any(src), source=src)
    yield s, src, tmp_path / "store"
    s.close()


def edit_source(src, **changes):
    d = json.loads(src.read_text())
    for addr, change in changes.items():
        next(c for c in d["cells"] if c["addr"] == addr).update(change)
    src.write_text(json.dumps(d, indent=2))


def short(keys):
    return [k.split("!")[-1] for k in keys]


def n32(payload):
    return next(t for t in payload["totals"] if t["key"] == f"{S}!N32")


def test_a_total_explains_where_it_comes_from(wb):
    s, _, _ = wb
    t = n32(api.report(s, total="N32"))
    assert t["label"] == "Cost Range" and round(t["value"]) == 24_832_154
    assert t["built_from"] == {"cells": 18, "max_hops": 6}
    assert short(i["cell"] for i in t["inputs"]) == ["G14", "I14", "L15", "L16", "L17"]
    assert short(t["empty_inputs"]) == ["P18", "P19"]
    typed = {i["cell"].split("!")[-1]: i["numbers"] for i in t["typed_numbers"]}
    assert typed["L14"] == [28000.0, 1.1] and typed["L29"] == [1.3] and typed["L25"] == [0.3016]


def test_problems_follow_the_cells_that_should_have_read_them(wb):
    s, _, _ = wb
    report = api.report(s)
    by_key = {t["key"].split("!")[-1]: t for t in report["totals"]}
    ignored = lambda t: short(p["cell"] for p in t["problems"]["open"] if p["kind"] == "input_ignored")
    assert ignored(by_key["N32"]) == ["I29"]  # L29 should read I29, and L29 feeds N32
    assert ignored(by_key["L32"]) == ["I30"]  # L30 should read I30, and L30 feeds only L32


def test_decisions_and_outside_changes_show_up_with_their_reasons(wb):
    s, src, _ = wb
    s.decide(f"{S}!N32", "intentional", "signed off", by="finance")
    edit_source(src, I14={"value": 30}, N32={"value": 26_000_000})
    t = n32(api.report(s, total="N32"))
    (d,) = [d for d in t["decisions"] if d["cell"] == f"{S}!N32"]
    assert d["status"] == "needs_re_review" and d["reason"] == "upstream_changed" and short(d["changed_upstream"]) == ["I14"]
    (entry,) = t["timeline"]
    assert entry["kind"] == "outside" and short(entry["cells"]) == ["I14"]
    assert entry["delta"] == pytest.approx(26_000_000 - 24_832_153.8816, abs=1)
    assert t["last_changed"]["tseq"] == entry["tseq"]


def test_edits_and_overrides_are_in_the_timeline_and_since_filters_them(wb):
    s, _, _ = wb
    s.decide(f"{S}!L29", "intentional", "30% range agreed")
    s.apply(f"{S}!L29", formula="L27*(1+I29)", override_reason="finance asked", by="agent")
    s.apply(f"{S}!L14", formula="I14*28000*1.15*G14", by="agent")
    t = n32(api.report(s, total="N32"))
    first, second = t["timeline"]
    assert first["kind"] == "edit" and first["override_reason"] == "finance asked" and first["overrode"]
    assert second["delta"] == pytest.approx(892_606, abs=1)
    later = n32(api.report(s, total="N32", since="2999-01-01"))
    assert later["timeline"] == [] and later["last_changed"] is None and later["built_from"]["cells"] > 0


def test_which_totals_are_reported(wb):
    s, _, _ = wb
    assert short(t["key"] for t in api.report(s)["totals"]) == ["G20", "L32", "N32"]
    assert short(t["key"] for t in api.report(s, sheet=S)["totals"]) == ["G20", "L32", "N32"]
    with pytest.raises(api.ApiError) as exc:
        api.report(s, sheet="No Such Sheet")
    assert exc.value.kind == "usage"
    with pytest.raises(api.ApiError) as exc:
        api.report(s, total="ZZ999")
    assert exc.value.kind == "unknown_cell"


def test_the_report_writes_nothing(wb):
    s, _, store = wb
    def snapshot():
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in store.rglob("*")
                if p.is_file() and not p.name.startswith(".cypherlite")}
    before = snapshot()
    api.report(s)
    assert snapshot() == before


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_cli_markdown_and_json(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = str(tmp_path / "store")
    assert cw("load", str(src), "--store", store)[0] == 0
    code, out, _ = cw("report", "--total", "N32", "--store", store)
    assert code == 0 and "## Cost Range (N32) = 24,832,154" in out
    for section in ("**Built from:** 18 cells", "**Inputs:**", "**Empty cells read:** P18, P19",
                    "**Typed-in numbers", "**Decisions:** none", "**Open problems:**", "**Timeline:** none"):
        assert section in out
    code, out, _ = cw("report", "--store", store, "--json")
    assert code == 0 and len(json.loads(out)["totals"]) == 3
    code, out, _ = cw("report", "--total", "N32", "--sheet", S, "--store", store, "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "usage"


def test_decisions_cli_says_why_a_decision_needs_review(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = str(tmp_path / "store")
    cw("load", str(src), "--store", store)
    cw("decide", "N32", "--verdict", "intentional", "--note", "signed off", "--store", store)
    edit_source(src, I14={"value": 30})
    code, out, _ = cw("decisions", "--store", store)
    assert code == 0 and "needs_re_review (upstream changed: I14)" in out


def test_agents_get_the_report_tool(tmp_path):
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
        err, out = c.tool("report", total="N32")
        assert not err and out["totals"][0]["built_from"]["cells"] == 18
    finally:
        c.close()
