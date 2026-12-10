"""The smell pack: named, documented Cypher queries kept as a Relate markdown vault."""
import json
import shutil
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

from cellwise import api
from cellwise.checks import risks
from cellwise.graph import Store, load_smells
from cellwise.ingest import load_any

ROOT = Path(__file__).resolve().parents[1]
VAULT = ROOT / "vault"
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
FIXTURE = ROOT / "tests" / "fixtures" / "smells.cells.json"
GOLDEN = ROOT / "tests" / "golden"
OLD = ("input_ignored", "hardcoded_on_path")


@pytest.fixture()
def open_wb(tmp_path):
    stores = []

    def _open(src, name="store"):
        s = Store(tmp_path / name)
        s.__enter__()
        s.load(load_any(src), source=src)
        stores.append(s)
        return s

    yield _open
    for s in stores:
        s.close()


def as_json(rs):
    return json.loads(json.dumps([asdict(r) for r in rs]))


def test_the_pack_is_a_vault_of_documented_queries():
    smells = {s.name: s for s in load_smells(VAULT)}
    assert {"input-ignored", "hardcoded-on-path", "inconsistent-formula"} <= set(smells)
    for s in smells.values():
        assert s.title and len(s.text.split()) >= 20 and "RETURN" in s.query
        assert s.kind == s.name.replace("-", "_")
    (paper,) = smells["inconsistent-formula"].cites
    assert paper["year"] == 2018 and paper["url"] == "https://arxiv.org/abs/1901.11100"
    assert [s.order for s in load_smells(VAULT)] == sorted(s.order for s in smells.values())


def test_reading_the_vault_leaves_it_untouched():
    before = sorted(str(p.relative_to(VAULT)) for p in VAULT.rglob("*"))
    load_smells(VAULT)
    assert sorted(str(p.relative_to(VAULT)) for p in VAULT.rglob("*")) == before


@pytest.mark.skipif(shutil.which("relate") is None, reason="relate CLI not installed")
def test_judges_can_open_the_vault_with_the_relate_cli(tmp_path):
    copy = tmp_path / "vault"
    shutil.copytree(VAULT, copy, ignore=shutil.ignore_patterns(".relate", "*.lock", "*.writer", "log.md", "index.md"))
    p = subprocess.run(["relate", "--snapshot-format", "markdown", "--markdown-body-properties", "text",
                        "--database", str(copy), "--json", "-c",
                        "MATCH (s:Smell)-[:CITES]->(r:Research) RETURN s.name AS smell, r.year AS year"],
                       capture_output=True, text=True)
    assert {"smell": "inconsistent-formula", "year": 2018} in json.loads(p.stdout)["data"]


def test_cells_know_their_row_and_column(open_wb):
    c = open_wb(EXAMPLE).cell("El Paso Window Rock Study!L29")
    assert (c["row"], c["col"]) == (29, 12)


@pytest.mark.parametrize("name,src", [("el-paso", EXAMPLE), ("smells", FIXTURE)])
def test_moving_the_old_checks_into_cypher_changes_nothing(open_wb, name, src):
    got = [r for r in as_json(risks(open_wb(src))) if r["kind"] in OLD]
    assert got == json.loads((GOLDEN / f"{name}.risks.json").read_text())


def test_inconsistent_formula_in_a_row_and_in_a_column(open_wb):
    found = [r for r in risks(open_wb(FIXTURE)) if r.kind == "inconsistent_formula"]
    assert [r.cell for r in found] == ["S!J10", "S!N14"]  # never I10/K10, the consistent row or the two-cell row
    j10, n14 = found
    assert j10.evidence["direction"] == "row" and j10.evidence["neighbours"] == ["S!I10", "S!K10"]
    assert "J9*0.5895" in j10.detail and "I9*0.5995" in j10.detail
    assert n14.evidence["direction"] == "column" and n14.evidence["neighbour_formulas"] == ["M13*2", "M15*2"]


def test_the_real_example_has_no_inconsistent_formula(open_wb):
    assert api.risks(open_wb(EXAMPLE))["counts"] == {"input_ignored": 2, "hardcoded_on_path": 8, "inconsistent_formula": 0, "near_miss_number": 0, "range_stops_short": 0}


def test_a_cell_breaking_its_row_and_column_is_reported_once(tmp_path, open_wb):
    cells = [{"sheet": "G", "addr": f"{c}{r}", "formula": f"{c}{r - 1}*2" if (c, r) != ("B", 3) else "B2*7", "value": None}
             for c in "ABC" for r in (2, 3, 4)]
    src = tmp_path / "g.cells.json"
    src.write_text(json.dumps({"workbook": {"name": "g.xlsx", "source_sha256": "g", "sheets": ["G"]}, "cells": cells}))
    found = [r for r in risks(open_wb(src)) if r.kind == "inconsistent_formula"]
    assert [(r.cell, r.evidence["direction"]) for r in found] == [("G!B3", "row")]


def test_adding_a_check_is_adding_a_markdown_file(tmp_path, open_wb):
    vault = tmp_path / "vault"
    shutil.copytree(VAULT, vault, ignore=shutil.ignore_patterns(".relate", "*.lock", "*.writer", "log.md", "index.md"))
    (vault / "Smell" / "big-number.md").write_text(
        "---\ntype: Smell\nname: big-number\ntitle: Suspiciously big input\norder: 9\n"
        "query: |\n  MATCH (c:Cell) WHERE c.formula = '' AND c.num > 999\n  RETURN c.key AS cell, {value: c.num} AS evidence\n"
        "---\nA test smell.\n")
    s = open_wb(FIXTURE)
    big = [r for r in risks(s, vault=vault) if r.kind == "big_number"]
    assert [r.cell for r in big] == ["S!H9", "S!I9", "S!J9", "S!K9", "S!L9"]
    assert big[0].detail == "Suspiciously big input" and big[0].evidence == {"value": 1000.0}
    assert api.risks(s, vault=vault)["counts"]["big_number"] == 5


def test_a_broken_check_names_its_file(tmp_path, open_wb):
    vault = tmp_path / "vault"
    shutil.copytree(VAULT, vault, ignore=shutil.ignore_patterns(".relate", "*.lock", "*.writer", "log.md", "index.md"))
    (vault / "Smell" / "broken.md").write_text(
        "---\ntype: Smell\nname: broken\ntitle: Broken\norder: 9\nquery: |\n  MATCH (c:Cell RETURN c\n---\nBroken on purpose.\n")
    with pytest.raises(api.ApiError) as exc:
        api.risks(open_wb(FIXTURE), vault=vault)
    assert exc.value.kind == "bad_smell" and exc.value.exit_code == 1 and "broken" in exc.value.message


def test_the_payload_lists_the_pack(open_wb):
    p = api.risks(open_wb(EXAMPLE))
    names = [s["name"] for s in p["smells"]]
    assert names[:3] == ["input-ignored", "hardcoded-on-path", "inconsistent-formula"]
    assert p["smells"][2]["cites"][0]["title"].startswith("ExceLint")


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_cli_smells_and_risks(tmp_path):
    code, out, _ = cw("smells", "--json")
    assert code == 0 and "inconsistent-formula" in [s["name"] for s in json.loads(out)["smells"]]
    code, out, _ = cw("smells")
    assert code == 0 and "Barowy et al. 2018" in out
    src = tmp_path / "smells.cells.json"
    shutil.copy(FIXTURE, src)
    store = str(tmp_path / "store")
    cw("load", str(src), "--store", store)
    code, out, _ = cw("risks", "--store", store, "--json")
    assert code == 0 and json.loads(out)["counts"]["inconsistent_formula"] == 2
    code, out, _ = cw("risks", "--store", store)
    assert code == 0 and "2 formulas that break their neighbours' pattern" in out


def test_reading_a_fresh_copy_of_the_vault_writes_nothing_into_it(tmp_path):
    copy = tmp_path / "vault"
    shutil.copytree(VAULT, copy, ignore=shutil.ignore_patterns(".relate", "*.lock", "*.writer", "log.md", "index.md"))
    before = sorted(str(p.relative_to(copy)) for p in copy.rglob("*"))
    assert load_smells(copy)
    assert sorted(str(p.relative_to(copy)) for p in copy.rglob("*")) == before


def test_a_missing_vault_is_an_error_not_a_clean_bill_of_health(tmp_path, open_wb):
    s = open_wb(FIXTURE)
    with pytest.raises(api.ApiError) as exc:
        api.risks(s, vault=tmp_path / "no-such-vault")
    assert exc.value.kind == "usage" and exc.value.exit_code == 2 and "no-such-vault" in exc.value.message
    code, out, _ = cw("smells", "--vault", str(tmp_path / "no-such-vault"), "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "usage"


def test_zero_and_one_are_never_typed_in_numbers_even_beside_others(tmp_path, open_wb):
    cells = [{"sheet": "S", "addr": "A1", "formula": None, "value": 10},
             {"sheet": "S", "addr": "B1", "formula": "A1*1.5-1+0", "value": None}]
    src = tmp_path / "t.cells.json"
    src.write_text(json.dumps({"workbook": {"name": "t.xlsx", "source_sha256": "t", "sheets": ["S"]}, "cells": cells}))
    (r,) = [r for r in risks(open_wb(src)) if r.kind == "hardcoded_on_path"]
    assert r.evidence["typed_numbers"] == [1.5]


def test_near_miss_number_flags_a_slipped_constant_and_nothing_else(tmp_path, open_wb):
    rows = {  # each row: five formulas over the inputs above them; only the last row has a real slip
        2: ["0.059", "0.0591", "0.059", "0.0591", "0.059"],     # alternating values: a pattern, not a slip
        4: ["/31", "/31", "/28", "/31", "/31"],                 # days in a month differ by design
        6: ["*365", "*365", "*366", "*365", "*365"],            # leap year
        8: ["*0.6", "*0.6", "*0.25", "*0.6", "*0.6"],           # far off: a different number, not a near miss
        12: ["*0.5995", "*0.5995", "*0.5895", "*0.5995", "*0.5995"],
    }
    cells = []
    for r, ops in rows.items():
        for col, op in zip("ABCDE", ops):
            cells.append({"sheet": "N", "addr": f"{col}{r - 1}", "formula": None, "value": 100})
            f = f"{col}{r - 1}*{op}" if op[0].isdigit() else f"{col}{r - 1}{op}"
            cells.append({"sheet": "N", "addr": f"{col}{r}", "formula": f, "value": None})
    for col in "ABCDE":  # typed-in values written as formulas: nothing to compare against
        cells.append({"sheet": "N", "addr": f"{col}10", "formula": "7.379*2" if col == "C" else "7.18*2", "value": None})
    src = tmp_path / "n.cells.json"
    src.write_text(json.dumps({"workbook": {"name": "n.xlsx", "source_sha256": "n", "sheets": ["N"]}, "cells": cells}))
    found = [r for r in risks(open_wb(src)) if r.kind == "near_miss_number"]
    assert [(r.cell, r.evidence["used"], r.evidence["expected"]) for r in found] == [("N!C12", 0.5895, 0.5995)]
    assert found[0].detail.startswith("C12 uses 0.5895 where B12 and D12 on either side both use 0.5995")


def test_near_miss_number_on_the_fixture(open_wb):
    (r,) = [r for r in risks(open_wb(FIXTURE)) if r.kind == "near_miss_number"]
    assert r.cell == "S!J10" and r.evidence["direction"] == "row"


def test_whole_number_inputs_stored_as_integers_still_match(open_wb):
    """A browser (JavaScript) loads 12 as an integer; Cypher's 12 / 100 is then 0 unless the query forces decimals."""
    s = open_wb(FIXTURE)
    s.conn.execute("MATCH (c:Cell {key: 'S!B5'}) SET c.num = toInteger(c.num)")
    ignored = [r.cell for r in risks(s) if r.kind == "input_ignored"]
    assert "S!B5" in ignored


def _sheet(tmp_path, cells, name="rr"):
    src = tmp_path / f"{name}.cells.json"
    src.write_text(json.dumps({"workbook": {"name": f"{name}.xlsx", "source_sha256": name, "sheets": ["R"]},
                               "cells": [{"sheet": "R", "addr": a, "formula": f, "value": v} for a, f, v in cells]}))
    return src


def test_a_range_that_stops_short_of_the_numbers_below_it(tmp_path, open_wb):
    # Synthetic, shaped like the Reinhart-Rogoff error: an average that leaves out the last rows of its column.
    rows = [(f"A{r}", None, f"Country {r}") for r in range(2, 10)] + [(f"B{r}", None, 1.5 + r) for r in range(2, 10)]
    src = _sheet(tmp_path, rows + [("A11", None, "Average"), ("B11", "AVERAGE(B2:B6)", 5.5)])
    (found,) = [r for r in risks(open_wb(src)) if r.kind == "range_stops_short"]
    assert found.cell == "R!B11"
    assert found.evidence["range"] == "B2:B6" and found.evidence["skipped"] == ["R!B7", "R!B8", "R!B9"]
    assert "B7:B9" in found.detail and "AVERAGE(B2:B6)" in found.detail


def test_a_range_whose_next_cell_is_a_total_or_already_read_is_fine(tmp_path, open_wb):
    nums = [(f"B{r}", None, 10.0) for r in range(2, 6)]
    total_below = _sheet(tmp_path, nums + [("B6", "SUM(B2:B5)", 40.0)], "a")           # the next cell is the total itself
    read_below = _sheet(tmp_path, nums + [("B6", None, 3.0), ("C2", "SUM(B2:B5)", 40.0), ("C6", "B6*2", 6.0)], "b")
    short_range = _sheet(tmp_path, [("B2", None, 1.0), ("B3", None, 2.0), ("B4", None, 3.0), ("C2", "SUM(B2:B3)", 3.0)], "c")
    for src in (total_below, read_below, short_range):
        assert not [r for r in risks(open_wb(src, src.stem)) if r.kind == "range_stops_short"], src.stem


def test_a_real_enron_total_that_leaves_out_a_five_million_dollar_line(open_wb):
    s = open_wb(ROOT / "eval" / "workbooks" / "kevin_hyatt_000_1_1.pst.51.cells.json")
    (found,) = [r for r in risks(s) if r.kind == "range_stops_short"]
    assert found.cell == "Downstream of Station #2!L24" and found.evidence["skipped"] == ["Downstream of Station #2!L22"]
    assert found.detail == "=SUM(L15:L21) reads L15:L21, but L22 next to it holds a number no formula reads"
    assert s.cell("Downstream of Station #2!L22")["value"] == 5_000_000  # Gallup CS Mods
