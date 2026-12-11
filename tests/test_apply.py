"""apply: the one door edits go through. Decisions can block it; every write leaves a trail."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import openpyxl
import pytest

from cellwise.graph import Blocked, Store
from cellwise.ingest import load_any

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture()
def setup(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    s = Store(tmp_path / "store")
    s.__enter__()
    s.load(load_any(src), source=src)
    yield s, src, tmp_path / "store"
    s.close()


def cell_in(path, addr):
    return next(c for c in json.loads(path.read_text())["cells"] if c["addr"] == addr)


def test_apply_writes_the_workbook_and_the_graph(setup):
    s, src, store_dir = setup
    original = src.read_bytes()
    r = s.apply(f"{S}!L14", formula="I14*28000*1.15*G14")
    assert cell_in(src, "L14")["formula"] == "I14*28000*1.15*G14"
    assert cell_in(src, "N32")["value"] == pytest.approx(25_724_760, abs=1)
    assert s.cell(f"{S}!L14")["formula"] == "I14*28000*1.15*G14"
    (top,) = [t for t in s.impact(f"{S}!L14") if t.key.endswith("!N32")]
    assert top.value == pytest.approx(25_724_760, abs=1)
    assert (store_dir / r.backup).read_bytes() == original
    assert s.ensure_fresh() == "fresh"  # the graph was rebuilt from the written file


def test_every_apply_is_recorded(setup):
    s, _, _ = setup
    s.apply(f"{S}!L14", formula="I14*28000*1.15*G14", by="agent")
    (e,) = s.edits()
    assert e["cell"] == f"{S}!L14" and e["by"] == "agent"
    assert e["before_formula"] == "I14*28000*1.1*G14" and e["after_formula"] == "I14*28000*1.15*G14"
    n32 = next(t for t in e["totals"] if t["key"].endswith("!N32"))
    assert n32["after"] - n32["before"] == pytest.approx(892_606, abs=1)


def test_intentional_decision_blocks_and_nothing_is_touched(setup):
    s, src, store_dir = setup
    s.decide(f"{S}!L29", "intentional", "30% range agreed")
    before = src.read_bytes()
    with pytest.raises(Blocked) as exc:
        s.apply(f"{S}!L29", formula="L27*(1+I29)")
    assert exc.value.decision["note"] == "30% range agreed"
    assert src.read_bytes() == before
    assert s.edits() == []
    assert not (store_dir / "edits").exists()


def test_override_reason_lets_it_through_and_is_recorded(setup):
    s, src, _ = setup
    s.decide(f"{S}!L29", "intentional", "30% range agreed")
    s.apply(f"{S}!L29", formula="L27*(1+I29)", override_reason="finance asked to wire the input")
    assert cell_in(src, "L29")["formula"] == "L27*(1+I29)"
    assert s.edits()[0]["override_reason"] == "finance asked to wire the input"
    assert s.impact(f"{S}!I29") != []  # the input now counts


def test_accidental_decision_does_not_block(setup):
    s, _, _ = setup
    s.decide(f"{S}!L29", "accidental", "should read I29")
    s.apply(f"{S}!L29", formula="L27*(1+I29)")
    assert len(s.edits()) == 1


def test_decisions_and_edits_survive_the_rebuild(setup):
    s, _, _ = setup
    s.decide(f"{S}!L29", "accidental", "should read I29")
    s.apply(f"{S}!L29", formula="L27*(1+I29)")
    assert s.decision_for(f"{S}!L29")["status"] == "needs_re_review"  # the formula changed
    assert len(s.edits()) == 1


def test_xlsx_without_cached_values_is_recomputed_and_writable(tmp_path):
    path = tmp_path / "budget.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "B"
    ws["A1"], ws["B1"] = "Base", 100
    ws["A2"], ws["B2"] = "Total", "=B1*2"
    wb.save(path)  # openpyxl writes no cached values
    doc = load_any(path)
    assert doc.cells["B!B2"].value == 200 and doc.computed == ["B!B2"]
    with Store(tmp_path / "store") as s:
        s.load(doc, source=path)
        s.apply("B!B1", value=150)
        assert s.cell("B!B2")["value"] == 300
    assert openpyxl.load_workbook(path)["B"]["B2"].value == "=B1*2"


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_cli_blocked_exit_code_and_history(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = str(tmp_path / "store")
    cw("load", str(src), "--store", store)
    cw("decide", "L29", "--verdict", "intentional", "--note", "30% range agreed", "--store", store)
    code, out, _ = cw("apply", "L29", "--formula", "=L27*(1+I29)", "--store", store, "--json")
    err = json.loads(out)["error"]
    assert code == 4 and err["kind"] == "blocked_by_decision" and err["decision"]["verdict"] == "intentional"
    code, out, _ = cw("apply", "L14", "--formula", "I14*28000*1.15*G14", "--store", store, "--json")
    assert code == 0 and json.loads(out)["written"] is True
    code, out, _ = cw("history", "--store", store, "--json")
    assert [e["cell"].split("!")[1] for e in json.loads(out)["edits"]] == ["L14"]


def test_apply_human_output_and_unloaded_store_refusal(tmp_path):
    missing = tmp_path / "missing"
    for args in (["history"], ["apply", "L14", "--value", "1"]):
        code, out, _ = cw(*args, "--store", str(missing), "--json")
        assert code == 2 and json.loads(out)["error"]["kind"] == "no_graph"

    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = str(tmp_path / "store")
    cw("load", str(src), "--store", store)
    cw("decide", "L29", "--verdict", "intentional", "--note", "30% range agreed", "--store", store)
    code, out, _ = cw("apply", "L29", "--formula", "=L27*(1+I29)", "--store", store, "--json")
    assert code == 4
    assert json.loads(out)["error"]["message"] == (
        'a person marked L29 as intentional ("30% range agreed"); pass an override reason to change it anyway'
    )

    code, out, _ = cw("apply", "L14", "--formula", "I14*28000*1.15*G14", "--store", store)
    assert code == 0 and out.startswith("Applied:") and "backup: edits/" in out
    code, out, _ = cw("history", "--store", store)
    assert code == 0 and "L14" in out and "I14*28000*1.15*G14" in out


def test_apply_unsupported_xlsx_formula_and_untracked_store(tmp_path):
    path = tmp_path / "xnpv.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"], ws["B1"] = 10, "=XNPV(0.1,A1:A1,A1:A1)"
    ws["C1"] = "=B1*2"
    wb.save(path)
    doc = load_any(path)
    assert doc.cells["S!B1"].value is None and doc.cells["S!C1"].value is None
    assert doc.computed == []

    with Store(tmp_path / "untracked") as s:
        s.load(doc)
        with pytest.raises(ValueError, match="no source workbook"):
            s.apply("S!A1", value=20)


def test_a_decision_needing_re_review_does_not_block(setup):
    s, src, _ = setup
    s.decide(f"{S}!L29", "intentional", "30% range agreed")
    data = json.loads(src.read_text())
    next(c for c in data["cells"] if c["addr"] == "L29")["formula"] = "L27*1.35"  # someone changed it by hand
    src.write_text(json.dumps(data, indent=2))
    s.ensure_fresh()
    assert s.decision_for(f"{S}!L29")["status"] == "needs_re_review"
    s.apply(f"{S}!L29", formula="L27*(1+I29)")  # the verdict was about a formula that's gone
    assert len(s.edits()) == 1


def test_edits_stay_linked_to_their_cell_across_later_rebuilds(setup):
    s, src, _ = setup
    s.apply(f"{S}!L14", formula="I14*28000*1.15*G14")
    data = json.loads(src.read_text())
    next(c for c in data["cells"] if c["addr"] == "L25")["formula"] = "L23*0.31"  # an unrelated later change
    src.write_text(json.dumps(data, indent=2))
    assert s.ensure_fresh() == "reloaded"
    (e,) = s.edits()
    assert e["linked_cell"] == f"{S}!L14"


def test_a_source_on_another_drive_is_kept_by_its_full_path(tmp_path, monkeypatch):
    # On Windows a workbook on D: has no path relative to a store on C:; os.path.relpath raises ValueError.
    import os
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)

    def other_drive(path, start=None):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")
    monkeypatch.setattr(os.path, "relpath", other_drive)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        wb = s.conn.execute("MATCH (w:Workbook) RETURN w.input_path AS p").fetchall()
    assert Path(wb[0][0] if isinstance(wb[0], (list, tuple)) else wb[0]["p"]) == src.resolve()
