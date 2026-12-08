"""Saved scenarios: an analyst's projection, kept in the graph with its reasoning, re-run on a later file."""
import asyncio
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
from cellwise.mcp_server import build_server

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture()
def wb(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
    return tmp_path / "store", src


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def total(sc, key, when):
    return next(t for t in sc["totals"] if t["key"] == key)[when]


def test_a_saved_scenario_keeps_the_projection_and_the_reasoning_but_writes_nothing(wb):
    store, src = wb
    before = sha(src)
    with api.open_store(store) as s:
        sc = api.save_scenario(s, "L17", value=550000, name="Meter station +10%",
                               note="Vendor quote came in higher", by="analyst")
        listed = api.scenarios(s)["scenarios"]
    assert sha(src) == before  # the workbook is untouched
    assert sc["name"] == "Meter station +10%" and sc["note"] == "Vendor quote came in higher"
    assert sc["cell"] == f"{S}!L17" and sc["edit"] == {"value": 550000.0, "formula": None}
    assert total(sc, f"{S}!L32", "after") == pytest.approx(13_425_826.98, abs=1)
    assert [x["id"] for x in listed] == [sc["id"]]


def test_a_scenario_can_try_a_formula(wb):
    store, _ = wb
    with api.open_store(store) as s:
        sc = api.save_scenario(s, "L29", formula="L27*1.5", name="Wider upper range")
    assert total(sc, f"{S}!N32", "after") != total(sc, f"{S}!N32", "before")


def test_rerun_on_a_later_file_shows_then_and_now(wb):
    store, src = wb
    with api.open_store(store) as s:
        sc = api.save_scenario(s, "L17", value=550000, name="Meter station +10%")
    d = json.loads(src.read_text())  # days later, someone changes another cost outside Cellwise
    next(c for c in d["cells"] if c["addr"] == "L16").update({"value": 80000})
    src.write_text(json.dumps(d, indent=2))
    with api.open_store(store) as s:
        out = api.rerun_scenario(s, sc["id"])
        listed = api.scenarios(s)["scenarios"]
    assert out["workbook_changed"] is True and listed[0]["workbook_changed"] is True
    row = next(t for t in out["totals"] if t["key"] == f"{S}!L32")
    assert row["then_after"] == pytest.approx(13_425_826.98, abs=1)
    assert row["now_after"] > row["then_after"]  # L16 rose 30,000 since; the same edit now lands higher


def test_scenarios_stay_linked_to_their_cell_in_the_graph_after_a_reload(wb):
    store, src = wb
    with api.open_store(store) as s:
        api.save_scenario(s, "L17", value=550000, name="Meter station +10%")
    d = json.loads(src.read_text())
    next(c for c in d["cells"] if c["addr"] == "L16").update({"value": 80000})
    src.write_text(json.dumps(d, indent=2))
    with api.open_store(store) as s:
        api.scenarios(s)  # triggers the reload
        out = api.read_cypher(s, "MATCH (sc:Scenario)-[:TRIES]->(c:Cell) RETURN sc.name AS name, c.key AS cell")
    assert out["rows"] == [{"name": "Meter station +10%", "cell": f"{S}!L17"}] and out["warnings"] == []


def test_the_report_on_a_total_lists_the_scenarios_that_moved_it(wb):
    store, _ = wb
    with api.open_store(store) as s:
        api.save_scenario(s, "L17", value=550000, name="Meter station +10%", note="Vendor quote")
        rep = api.report(s, total="L32")
    (t,) = rep["totals"]
    assert [x["name"] for x in t["scenarios"]] == ["Meter station +10%"]
    assert t["scenarios"][0]["after"] == pytest.approx(13_425_826.98, abs=1)


def test_an_unknown_scenario_is_a_usage_error(wb):
    store, _ = wb
    with api.open_store(store) as s, pytest.raises(api.ApiError) as e:
        api.rerun_scenario(s, "sc-nope")
    assert e.value.exit_code == 2


def test_an_agent_saves_a_preview_without_a_ninth_tool(wb):
    store, src = wb
    server = build_server(store)
    tools = asyncio.run(server.list_tools())
    assert len(tools) == 8
    res = asyncio.run(server.call_tool("simulate_edit", {"cell": "L17", "value": 550000,
                                                         "save_as": "Meter station +10%", "note": "quote"}))
    out = json.loads(res.content[0].text)
    assert out["written"] is False and out["scenario"]["name"] == "Meter station +10%"
    with api.open_store(store) as s:
        assert api.scenarios(s)["scenarios"][0]["note"] == "quote"


def test_the_cli_saves_lists_and_reruns(wb):
    store, _ = wb

    def cw(*args):
        p = subprocess.run([sys.executable, "-m", "cellwise", *args, "--store", str(store), "--json"],
                           capture_output=True, text=True, cwd=ROOT)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)
    saved = cw("scenario", "save", "L17", "--value", "550000", "--name", "Meter station +10%", "--note", "quote")
    assert cw("scenario", "list")["scenarios"][0]["id"] == saved["id"]
    assert cw("scenario", "rerun", saved["id"])["workbook_changed"] is False
