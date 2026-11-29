"""Decisions live in the graph and follow their cell when rows move."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise.graph import Store
from cellwise.ingest import load_any
from cellwise.refs import to_r1c1

ROOT = Path(__file__).resolve().parents[1]


def test_r1c1_signatures():
    assert to_r1c1("I14*28000*1.1*G14", "L14") == "RC[-3]*28000*1.1*RC[-5]"
    assert to_r1c1("SUM(L14:L17)", "L20") == "SUM(R[-6]C:R[-3]C)"
    assert to_r1c1("$A$1+B2", "C3") == "R1C1+R[-1]C[-1]"
    assert to_r1c1("A$1*$B2", "C3") == "R1C[-2]*R[-1]C2"
    assert to_r1c1("LOG10(A1)", "A2") == "LOG10(R[-1]C)"
    assert to_r1c1("'Other Sheet'!B5*2", "B5") == "'Other Sheet'!RC*2"


def test_signature_survives_an_inserted_row():
    assert to_r1c1("I15*28000*1.1*G15", "L15") == to_r1c1("I14*28000*1.1*G14", "L14")


def wb(*rows):
    """rows: lists of (addr, formula, value)."""
    cells = [{"sheet": "S", "addr": a, "formula": f, "value": v} for row in rows for a, f, v in row]
    return {"workbook": {"name": "t.xlsx", "source_sha256": "x", "sheets": ["S"]}, "cells": cells}


HEAD = [("A1", None, "Item"), ("B1", None, "Cost")]
PIPE = lambda r, f="C{r}*1.1": [("A%d" % r, None, "Pipeline"), ("B%d" % r, f.format(r=r), None), ("C%d" % r, None, 100)]

V1 = wb(HEAD, PIPE(2), [("A3", None, "Total"), ("B3", "SUM(B2:B2)", None)])
V2_ROW_INSERTED = wb(HEAD, [("A2", None, "Permits"), ("B2", None, 50)], PIPE(3),
                     [("A4", None, "Total"), ("B4", "SUM(B2:B3)", None)])
V3_FORMULA_CHANGED = wb(HEAD, [("A2", None, "Permits"), ("B2", None, 50)], PIPE(3, "C{r}*1.2"),
                        [("A4", None, "Total"), ("B4", "SUM(B2:B3)", None)])
V4_ROW_DELETED = wb(HEAD, [("A2", None, "Permits"), ("B2", None, 50)],
                    [("A3", None, "Total"), ("B3", "SUM(B2:B2)", None)])


@pytest.fixture()
def setup(tmp_path):
    src = tmp_path / "t.cells.json"
    src.write_text(json.dumps(V1))
    s = Store(tmp_path / "store")
    s.__enter__()
    s.load(load_any(src), source=src)
    yield s, src
    s.close()


def test_decide_and_read_back(setup):
    s, _ = setup
    d = s.decide("S!B2", "intentional", "agreed with finance")
    assert d["status"] == "current" and d["cell"] == "S!B2" and d["id"].startswith("d-")
    assert s.decision_for("S!B2")["note"] == "agreed with finance"
    assert s.decision_for("S!B3") is None


def test_bad_verdict_and_unknown_cell(setup):
    s, _ = setup
    with pytest.raises(ValueError):
        s.decide("S!B2", "maybe", "")
    with pytest.raises(KeyError):
        s.decide("S!Z99", "intentional", "")


def test_decision_follows_its_cell_when_a_row_is_inserted(setup):
    s, src = setup
    s.decide("S!B2", "intentional", "keep the 10% markup")
    src.write_text(json.dumps(V2_ROW_INSERTED))
    assert s.ensure_fresh() == "reloaded"
    (d,) = s.decisions()
    assert d["cell"] == "S!B3" and d["status"] == "current" and d["anchor_key"] == "S!B2"
    assert s.decision_for("S!B3")["verdict"] == "intentional"
    assert s.decision_for("S!B2") is None  # B2 is now the Permits row


def test_changed_formula_needs_re_review(setup):
    s, src = setup
    s.decide("S!B2", "intentional", "keep the 10% markup")
    src.write_text(json.dumps(V3_FORMULA_CHANGED))
    s.ensure_fresh()
    (d,) = s.decisions()
    assert d["cell"] == "S!B3" and d["status"] == "needs_re_review"


def test_deleted_cell_orphans_the_decision_but_keeps_it(setup):
    s, src = setup
    s.decide("S!B2", "accidental", "should read the markup input")
    src.write_text(json.dumps(V4_ROW_DELETED))
    s.ensure_fresh()
    (d,) = s.decisions()
    assert d["status"] == "orphaned" and d["cell"] is None and d["note"] == "should read the markup input"


def test_latest_decision_wins(setup):
    s, _ = setup
    s.decide("S!B2", "accidental", "first look")
    s.decide("S!B2", "intentional", "second look")
    assert s.decision_for("S!B2")["note"] == "second look"
    assert [d["seq"] for d in s.decisions()] == [1, 2]


def test_simulate_leaves_decisions_alone(setup):
    s, _ = setup
    s.decide("S!B2", "intentional", "keep")
    s.simulate("S!B2", formula="C2*1.5")
    assert s.decision_for("S!B2")["status"] == "current"


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_decide_cli_and_risks_show_the_decision(tmp_path):
    example = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
    store = tmp_path / "store"
    cw("load", str(example), "--store", str(store))
    code, out, _ = cw("decide", "L29", "--verdict", "intentional", "--note", "30% range agreed", "--store", str(store), "--json")
    assert code == 0 and json.loads(out)["status"] == "current"
    code, out, _ = cw("risks", "--store", str(store), "--json")
    l29 = next(r for r in json.loads(out)["risks"] if r["kind"] == "hardcoded_on_path" and r["cell"].endswith("!L29"))
    assert l29["decision"]["verdict"] == "intentional"
    code, out, _ = cw("decide", "L29", "--verdict", "nope", "--note", "", "--store", str(store), "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "usage"
    code, out, _ = cw("decisions", "--store", str(store), "--json")
    assert len(json.loads(out)["decisions"]) == 1


def test_unlabelled_decision_re_reviews_at_same_address_and_closest_row_wins(tmp_path):
    v1 = wb([("B2", "10*2", None)], [("A4", None, "Dup"), ("B4", None, "Cost")],
            [("A5", None, "Dup"), ("B5", "C5*1.1", None), ("C5", None, 10)],
            [("A8", None, "Dup"), ("B8", "C8*1.1", None), ("C8", None, 20)])
    v2 = wb([("B2", "10*3", None)], [("A4", None, "Dup"), ("B4", None, "Cost")],
            [("A5", None, "Dup"), ("B5", "C5*1.1", None), ("C5", None, 10)],
            [("A7", None, "Dup"), ("B7", "C7*1.1", None), ("C7", None, 20)])
    src = tmp_path / "m.cells.json"
    src.write_text(json.dumps(v1))
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        s.decide("S!B2", "intentional", "unlabelled constant")
        s.decide("S!B8", "intentional", "second dup row")
        src.write_text(json.dumps(v2))
        assert s.ensure_fresh() == "reloaded"
        d1, d2 = s.decisions()
        assert d1["cell"] == "S!B2" and d1["status"] == "needs_re_review"
        assert d2["cell"] == "S!B7" and d2["status"] == "current"


def test_decide_and_decisions_human_and_missing_store(tmp_path):
    missing = tmp_path / "missing"
    for args in (["decisions"], ["decide", "L29", "--verdict", "intentional", "--note", "ok"]):
        code, out, _ = cw(*args, "--store", str(missing), "--json")
        assert code == 2 and json.loads(out)["error"]["kind"] == "no_graph"

    example = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
    store = tmp_path / "store"
    cw("load", str(example), "--store", str(store))
    cw("decide", "L29", "--verdict", "intentional", "--note", "agreed with finance", "--store", str(store))
    code, out, _ = cw("risks", "--store", str(store))
    assert code == 0 and "[decided: intentional, current]" in out
    code, out, _ = cw("decisions", "--store", str(store))
    assert code == 0 and "agreed with finance" in out and "L29 (Est. Costs)" in out


def test_ambiguous_match_orphans_rather_than_guessing(setup):
    s, src = setup
    s.decide("S!B2", "intentional", "keep the 10% markup")
    two_pipelines = wb(HEAD, PIPE(2, "C{r}*1.2"), PIPE(3, "C{r}*1.3"),
                       [("A4", None, "Total"), ("B4", "SUM(B2:B3)", None)])
    src.write_text(json.dumps(two_pipelines))
    s.ensure_fresh()
    (d,) = s.decisions()
    assert d["status"] == "orphaned"  # two "Pipeline · Cost" cells, neither unchanged: don't pick one
