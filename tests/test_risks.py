"""Checks: find what's wrong in a workbook before anyone edits it."""
import os
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise.checks import risks
from cellwise.graph import Store
from cellwise.ingest import build, load_any

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture()
def store(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        yield s


def by_kind(rs, kind):
    return {r.cell.split("!")[1]: r for r in rs if r.kind == kind}


def test_inputs_the_sheet_ignores_are_found(store):
    ign = by_kind(risks(store), "input_ignored")
    assert set(ign) == {"I29", "I30"}
    assert ign["I29"].evidence["used_instead_in"] == f"{S}!L29"
    assert ign["I29"].evidence["typed_number"] == pytest.approx(1.3)
    assert ign["I29"].evidence["relation"] == "1+x"
    assert ign["I30"].evidence["used_instead_in"] == f"{S}!L30"
    assert ign["I30"].evidence["relation"] == "1-x"
    assert ign["I29"].totals == [f"{S}!N32"]


def test_typed_in_numbers_on_the_way_to_a_total(store):
    hard = by_kind(risks(store), "hardcoded_on_path")
    assert set(hard) == {"L14", "P14", "P15", "P16", "P17", "L25", "L29", "L30"}
    assert hard["L14"].evidence["typed_numbers"] == [28000, 1.1]
    assert hard["L14"].evidence["also_in"] == {"28000": [f"{S}!P14"]}
    assert hard["P15"].evidence["also_in"]["0.2"] == [f"{S}!P14", f"{S}!P16", f"{S}!P17"]
    assert hard["L14"].totals == [f"{S}!L32", f"{S}!N32"]


def test_order_is_ignored_inputs_first_then_by_position(store):
    keys = [(r.kind, r.cell.split("!")[1]) for r in risks(store)]
    assert keys[:2] == [("input_ignored", "I29"), ("input_ignored", "I30")]
    assert [k for _, k in keys[2:]] == ["L14", "P14", "P15", "P16", "P17", "L25", "L29", "L30"]


def _tiny(tmp_path, formula):
    raw = [
        {"sheet": "S", "addr": "A1", "formula": None, "value": "Contingency"},
        {"sheet": "S", "addr": "B1", "formula": None, "value": 0.3},
        {"sheet": "S", "addr": "C1", "formula": formula, "value": None},
        {"sheet": "S", "addr": "A2", "formula": None, "value": "Base"},
        {"sheet": "S", "addr": "B2", "formula": None, "value": 100},
    ]
    s = Store(tmp_path / "tiny")
    s.__enter__()
    s.load(build("tiny", "x", ["S"], raw))
    return s


def test_wired_input_is_not_flagged(tmp_path):
    s = _tiny(tmp_path, "B2*(1+B1)")
    try:
        assert risks(s) == []  # B1 feeds C1; the literal 1 is trivial
    finally:
        s.close()


def test_unwired_input_is_flagged(tmp_path):
    s = _tiny(tmp_path, "B2*1.3")
    try:
        kinds = sorted(r.kind for r in risks(s))
        assert kinds == ["hardcoded_on_path", "input_ignored"]
    finally:
        s.close()


def test_input_on_another_row_is_not_matched(tmp_path):
    raw = [
        {"sheet": "S", "addr": "B1", "formula": None, "value": 0.3},
        {"sheet": "S", "addr": "B2", "formula": None, "value": 100},
        {"sheet": "S", "addr": "C2", "formula": "B2*1.3", "value": None},
    ]
    with Store(tmp_path / "t") as s:
        s.load(build("t", "x", ["S"], raw))
        assert by_kind(risks(s), "input_ignored") == {}


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_risks_cli_json(tmp_path):
    store = tmp_path / "store"
    assert cw("load", str(EXAMPLE), "--store", str(store))[0] == 0
    code, out, _ = cw("risks", "--store", str(store), "--json")
    assert code == 0
    p = json.loads(out)
    assert p["counts"] == {"input_ignored": 2, "hardcoded_on_path": 8, "inconsistent_formula": 0, "near_miss_number": 0, "range_stops_short": 0}  # every smell is counted
    assert p["risks"][0]["cell"] == f"{S}!I29"
    assert p["freshness"] == "fresh"


def test_risks_cli_refuses_a_stale_graph(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = tmp_path / "store"
    cw("load", str(src), "--store", str(store))
    src.unlink()
    code, out, _ = cw("risks", "--store", str(store), "--json")
    assert code == 3
    assert json.loads(out)["error"]["kind"] == "stale_graph"


def test_risks_stays_fast_on_a_60x60_workbook(tmp_path):
    import time
    from cellwise.refs import num_to_col

    n = 60
    raw = [{"sheet": "S", "addr": f"A{r}", "formula": None, "value": 2} for r in range(1, n + 1)]
    for r in range(1, n + 1):
        for c in range(2, n + 1):
            prev = num_to_col(c - 1)
            raw.append({
                "sheet": "S",
                "addr": f"{num_to_col(c)}{r}",
                "formula": f"SUM(A{r}:{prev}{r})*1.1",
                "value": None,
            })
    doc = build("dense60.xlsx", "0" * 64, ["S"], raw)
    with Store(tmp_path / "dense60") as s:
        s.load(doc)
        t0 = time.perf_counter()
        rs = risks(s)
        elapsed = time.perf_counter() - t0
    assert len(rs) == n * (n - 1)
    # Shared CI runners are two to three times slower than a laptop, so they get a wider bound.
    assert elapsed < (15.0 if os.environ.get("CI") else 5.0), f"risks took {elapsed:.2f}s"


def test_input_that_feeds_is_never_ignored_even_if_its_number_is_typed_nearby(tmp_path):
    s = _tiny(tmp_path, "B2*B1+1.3")  # B1 is wired in; 1.3 = 1+B1 is a coincidence, not a bypass
    try:
        assert by_kind(risks(s), "input_ignored") == {}
    finally:
        s.close()


def test_commands_refuse_a_store_that_was_never_loaded(tmp_path):
    missing = tmp_path / "nothing-here"
    for args in (["risks"], ["impact", "L14"], ["simulate", "L14", "--value", "1"]):
        code, out, _ = cw(*args, "--store", str(missing), "--json")
        assert code == 2 and json.loads(out)["error"]["kind"] == "no_graph", args
    assert not missing.exists()  # and no empty store was created by accident
