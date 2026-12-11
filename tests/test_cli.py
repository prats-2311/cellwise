"""The CLI is the judge's (and the judge's agent's) way in: stable JSON and meaningful exit codes."""
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CELLS = ROOT / "cellwise" / "examples" / "el-paso.cells.json"


def cw(*args, cwd=ROOT):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=cwd)
    return p.returncode, p.stdout, p.stderr


def test_load_then_impact_json(tmp_path):
    store = tmp_path / "store"
    code, out, _ = cw("load", str(CELLS), "--store", str(store), "--json")
    assert code == 0
    loaded = json.loads(out)
    assert loaded["workbook"]["name"] == "el-paso-window-rock-2001.xls"
    assert loaded["cells"] > 60 and loaded["feeds"] == 32

    code, out, _ = cw("impact", "L14", "--store", str(store), "--json")  # single-sheet shorthand
    assert code == 0
    res = json.loads(out)
    assert res["cell"]["key"].endswith("!L14")
    assert res["cell"]["formula"] == "I14*28000*1.1*G14"
    tops = {t["key"].split("!")[1]: t for t in res["totals"]}
    assert set(tops) == {"L32", "N32"}
    assert tops["N32"]["hops"] == 5
    assert tops["N32"]["label"] == "Cost Range"
    assert round(tops["N32"]["value"]) == 24_832_154


def test_unknown_cell_is_a_usage_error_with_json(tmp_path):
    store = tmp_path / "store"
    cw("load", str(CELLS), "--store", str(store))
    code, out, _ = cw("impact", "ZZ999", "--store", str(store), "--json")
    assert code == 2
    assert json.loads(out)["error"]["kind"] == "unknown_cell"


def test_human_output_names_the_path(tmp_path):
    store = tmp_path / "store"
    cw("load", str(CELLS), "--store", str(store))
    code, out, _ = cw("impact", "L14", "--store", str(store))
    assert code == 0
    assert "Cost Range" in out and "24,832,154" in out and "L14 → " in out


def test_demo_runs_with_no_key_and_no_setup(tmp_path):
    code, out, err = cw("demo", "--json", cwd=tmp_path)
    assert code == 0, err
    res = json.loads(out)
    assert res["workbook"]["name"] == "el-paso-window-rock-2001.xls"
    assert {t["key"].split("!")[1] for t in res["impact"]["totals"]} == {"L32", "N32"}


def test_impact_stays_fast_on_a_dense_workbook(tmp_path):
    """Guards the path-explosion trap: a 60x60 grid where every cell feeds the next row's neighbours."""
    from cellwise.graph import Store
    from cellwise.ingest import build
    from cellwise.refs import num_to_col

    n = 60
    raw = [{"sheet": "S", "addr": f"{num_to_col(c)}1", "formula": None, "value": 1} for c in range(1, n + 1)]
    for r in range(2, n + 1):
        for c in range(1, n + 1):
            left, right = num_to_col(max(1, c - 1)), num_to_col(min(n, c + 1))
            raw.append({"sheet": "S", "addr": f"{num_to_col(c)}{r}",
                        "formula": f"{left}{r-1}+{num_to_col(c)}{r-1}+{right}{r-1}", "value": None})
    doc = build("dense.xlsx", "0" * 64, ["S"], raw)
    with Store(tmp_path / "dense") as s:
        s.load(doc)
        t = time.perf_counter()
        totals = s.impact("S!A1")
        elapsed = time.perf_counter() - t
    assert len(totals) > 0
    assert elapsed < 1.0, f"impact took {elapsed:.2f}s"


def _store_with_tracked_source(tmp_path):
    import shutil
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(CELLS, src)
    store = tmp_path / "store"
    assert cw("load", str(src), "--store", str(store))[0] == 0
    return src, store


def test_simulate_json_shows_before_after_and_writes_nothing(tmp_path):
    _, store = _store_with_tracked_source(tmp_path)
    code, out, _ = cw("simulate", "L14", "--formula", "I14*28000*1.15*G14", "--store", str(store), "--json")
    assert code == 0
    res = json.loads(out)
    top = {t["key"].split("!")[1]: t for t in res["totals"]}["N32"]
    assert top["after"] > top["before"] and round(top["delta"]) == round(top["after"] - top["before"])
    assert res["written"] is False and res["freshness"] == "fresh"


def test_simulate_on_the_ignored_input_says_nothing_moves(tmp_path):
    _, store = _store_with_tracked_source(tmp_path)
    code, out, _ = cw("simulate", "I29", "--value", "0.2", "--store", str(store))
    assert code == 0
    assert "no final total reads this cell" in out


def test_missing_source_is_refused_with_exit_3(tmp_path):
    src, store = _store_with_tracked_source(tmp_path)
    src.unlink()
    code, out, _ = cw("impact", "L14", "--store", str(store), "--json")
    assert code == 3
    assert json.loads(out)["error"]["kind"] == "stale_graph"


def test_changed_source_is_reloaded_and_reported(tmp_path):
    src, store = _store_with_tracked_source(tmp_path)
    src.write_text(src.read_text().replace('"I14*28000*1.1*G14"', '"I14*28000*1.2*G14"'))
    code, out, _ = cw("impact", "L14", "--store", str(store), "--json")
    assert code == 0
    res = json.loads(out)
    assert res["freshness"] == "reloaded" and res["cell"]["formula"] == "I14*28000*1.2*G14"


def test_reset_demo_rebuilds_the_committed_store_byte_for_byte(tmp_path):
    p = subprocess.run([sys.executable, "-m", "cellwise", "reset-demo", "--store", str(tmp_path / "el-paso")],
                       capture_output=True, text=True, cwd=ROOT)
    assert p.returncode == 0, p.stderr
    tracked = subprocess.run(["git", "ls-files", "data/el-paso"], capture_output=True, text=True, cwd=ROOT).stdout.split()
    for rel in tracked:  # so demo then reset-demo leaves git status clean
        name = rel.split("data/el-paso/", 1)[1]
        rebuilt = tmp_path / "el-paso" / name
        assert rebuilt.exists(), name
        assert rebuilt.read_bytes() == (ROOT / rel).read_bytes(), name


def test_human_output_survives_a_console_that_cannot_print_arrows(tmp_path):
    # A Windows console is often cp1252, which has no "→"; the command must still succeed.
    import os
    store = tmp_path / "store"
    cw("load", str(CELLS), "--store", str(store))
    p = subprocess.run([sys.executable, "-m", "cellwise", "impact", "L14", "--store", str(store)],
                       capture_output=True, cwd=ROOT, env={**os.environ, "PYTHONIOENCODING": "cp1252"})
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    assert b"Cost Range" in p.stdout
