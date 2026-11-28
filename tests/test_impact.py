"""Golden tests on a real Enron workbook: El Paso Window Rock cost study, 2001-12-11."""
from pathlib import Path

import pytest

from cellwise.graph import Store
from cellwise.ingest import load_cells_json

EXAMPLE = Path(__file__).resolve().parents[1] / "cellwise" / "examples" / "el-paso.cells.json"
SHEET = "El Paso Window Rock Study"


@pytest.fixture()
def store(tmp_path):
    doc = load_cells_json(EXAMPLE)
    with Store(tmp_path / "el-paso") as s:
        s.load(doc)
        yield s


def test_ingest_builds_feeds_edges_from_formulas():
    doc = load_cells_json(EXAMPLE)
    assert doc.name == "el-paso-window-rock-2001.xls"
    assert len(doc.source_sha256) == 64
    assert (f"{SHEET}!L23", f"{SHEET}!L25") in doc.edges  # L25 = L23*0.3016
    assert (f"{SHEET}!I29", f"{SHEET}!L29") not in doc.edges  # L29 = L27*1.3 ignores the I29 input


def test_labels_come_from_the_sheet_text():
    doc = load_cells_json(EXAMPLE)
    assert doc.cells[f"{SHEET}!L14"].col_label == "Est. Costs"
    assert doc.cells[f"{SHEET}!L25"].row_label == "Tax Gross Up"
    assert doc.cells[f"{SHEET}!N32"].row_label == "Cost Range"


def test_impact_of_the_markup_cell_reaches_both_ends_of_the_cost_range(store):
    totals = {t.key: t for t in store.impact(f"{SHEET}!L14")}
    assert set(totals) == {f"{SHEET}!L32", f"{SHEET}!N32"}
    top = totals[f"{SHEET}!N32"]
    assert top.value == pytest.approx(24_832_153.8816)
    assert top.path[0] == f"{SHEET}!L14" and top.path[-1] == f"{SHEET}!N32"
    assert len(top.path) - 1 == 5  # shortest route, in hops
    assert totals[f"{SHEET}!L32"].value == pytest.approx(13_371_159.7824)


def test_a_total_has_no_downstream_impact(store):
    assert store.impact(f"{SHEET}!N32") == []


def test_unknown_cell_raises_keyerror(store):
    with pytest.raises(KeyError):
        store.impact(f"{SHEET}!ZZ999")


def test_store_is_a_json_directory_that_judges_can_read(tmp_path):
    doc = load_cells_json(EXAMPLE)
    with Store(tmp_path / "s") as s:
        s.load(doc)
    assert (tmp_path / "s" / "graph.json").exists()
    with Store(tmp_path / "s") as s:  # reopen: data persisted
        assert s.workbook()["source_sha256"] == doc.source_sha256
        assert s.counts() == {"cells": len(doc.cells), "feeds": len(doc.edges)}
