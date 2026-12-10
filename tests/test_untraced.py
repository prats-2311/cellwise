"""What Cellwise can't trace: one rule in Python (cellwise/refs.py) and in the page (web/parse.js), kept in step."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cellwise.refs import untraced

ROOT = Path(__file__).resolve().parents[1]
SHEETS = {"S", "Fuel Summary", "Edison Int'l "}
CASES = [
    ("SUM(L15:L21)", []),
    ("'Fuel Summary'!B4*2", []),
    ("ROUND(L27*1.3,0)+LOG10(A2)", []),
    ("IF(A1>0,TRUE,FALSE)", []),
    ("1.5E+3*A1", []),
    ('A1&"Revenue and costs"', []),
    ("Revenue*TaxRate", ["the name Revenue, defined elsewhere in the workbook", "the name TaxRate, defined elsewhere in the workbook"]),
    ("SUM(Sales_2001)", ["the name Sales_2001, defined elsewhere in the workbook"]),
    ('INDIRECT("A"&B2)+1', ["INDIRECT, which picks its cells only when Excel runs it"]),
    ("OFFSET(A1,1,1)", ["OFFSET, which picks its cells only when Excel runs it"]),
    ("SUM(A:A)", ["the whole-column range A:A"]),
    ("SUM(2:2)", ["the whole-row range 2:2"]),
    ("[1]Sheet1!A1*2", ["another workbook ([1]Sheet1)"]),
    ("Other!C3+S!A1", ["a sheet that is not in this file (Other)"]),
    ("#REF!+A1", ["a broken reference (#REF!)"]),
    ("+'Edison Int'l '!Q8", ["the sheet 'Edison Int'l ', whose name has an apostrophe"]),
]


@pytest.mark.parametrize("formula,expected", CASES)
def test_python_names_what_it_cannot_trace(formula, expected):
    assert untraced(formula, SHEETS) == expected


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_names_the_same_things():
    script = (f"import {{ untraced }} from '{(ROOT / 'web' / 'parse.js').as_uri()}';"
              f"const cases = {json.dumps([f for f, _ in CASES])}; const sheets = new Set({json.dumps(sorted(SHEETS))});"
              "console.log(JSON.stringify(cases.map((f) => untraced(f, sheets))));")
    p = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout) == [e for _, e in CASES]


def _named_sheet(tmp_path):
    cells = [("A2", None, "Price"), ("B2", None, 10.0), ("A3", None, "Units"), ("B3", None, 4.0),
             ("A4", None, "Revenue"), ("B4", "Price*Units", 40.0), ("A5", None, "Total"), ("B5", "B4+B2", 50.0)]
    src = tmp_path / "named.cells.json"
    src.write_text(json.dumps({"workbook": {"name": "named.xlsx", "source_sha256": "named", "sheets": ["S"]},
                               "cells": [{"sheet": "S", "addr": a, "formula": f, "value": v} for a, f, v in cells]}))
    return src


def test_impact_warns_when_the_file_has_formulas_it_cannot_trace(tmp_path):
    from cellwise import api
    from cellwise.graph import Store
    from cellwise.ingest import load_any
    src = _named_sheet(tmp_path)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        p = api.impact(s, "B3")  # B3 feeds B4 through the names Price and Units, which the graph cannot see
    assert p["total_count"] == 0
    assert p["untraced"] == [{"cell": "S!B4", "formula": "Price*Units", "reasons": [
        "the name Price, defined elsewhere in the workbook", "the name Units, defined elsewhere in the workbook"]}]
    assert "1 formula in this file" in p["warning"] and "may be missing" in p["warning"]


def test_impact_on_a_fully_traced_file_has_no_warning(tmp_path):
    from cellwise import api
    from cellwise.graph import Store
    from cellwise.ingest import load_any
    src = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        p = api.impact(s, "L14")
    assert "untraced" not in p and "warning" not in p
