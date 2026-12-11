"""The demo path: one command tells the whole story, keyless, and leaves the repo untouched."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise.graph import Store

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
DEMO_STORE = ROOT / "data" / "el-paso"
STEPS = ["impact", "risks", "simulate_input", "simulate_fix", "decide",
         "apply_blocked", "apply_override", "simulate_input_after", "history"]


def tree_hash(*dirs):
    h = hashlib.sha256()
    for d in dirs:
        for p in sorted(d.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and not p.name.startswith(".cypherlite"):
                h.update(str(p.relative_to(d.parent)).encode() + p.read_bytes())
    return h.hexdigest()


def cw(*args, env=None):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT,
                       env={**os.environ, **(env or {})})
    return p.returncode, p.stdout, p.stderr


def test_demo_tells_the_whole_story_and_touches_nothing():
    before = tree_hash(ROOT / "cellwise" / "examples", ROOT / "data")
    code, out, _ = cw("demo", "--json")
    assert code == 0
    d = json.loads(out)
    assert [s["key"] for s in d["steps"]] == STEPS
    assert [s["exit_code"] for s in d["steps"]] == [0, 0, 0, 0, 0, 4, 0, 0, 0]
    assert d["steps"][5]["result"]["kind"] == "blocked_by_decision"
    assert d["summary"]["label"] == "Cost Range" and d["summary"]["before_fix_delta"] == 0
    assert d["summary"]["after_fix_delta"] == pytest.approx(1_910_166, abs=1)
    assert all(s["command"].startswith("cellwise ") for s in d["steps"])
    assert tree_hash(ROOT / "cellwise" / "examples", ROOT / "data") == before


def test_demo_human_output_shows_commands_and_the_money():
    code, out, _ = cw("demo")
    assert code == 0
    assert "$ cellwise impact L14 --store data/el-paso" in out
    assert "[6/9]" in out and "marked L29 as intentional" in out
    assert "+1,910,166" in out and "cellwise reset-demo" in out


def test_the_committed_demo_store_writes_its_own_workbook_not_the_package():
    with Store(DEMO_STORE, read_only=True) as s:
        assert s.workbook()["input_path"] == "../el-paso.cells.json"
    assert (ROOT / "data" / "el-paso.cells.json").read_bytes() == EXAMPLE.read_bytes()


def copy_demo(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    shutil.copytree(DEMO_STORE, data / "el-paso", ignore=shutil.ignore_patterns("edits"))
    shutil.copy(ROOT / "data" / "el-paso.cells.json", data / "el-paso.cells.json")
    return data


def test_reset_demo_puts_everything_back(tmp_path):
    data = copy_demo(tmp_path)
    store = str(data / "el-paso")
    package_before = EXAMPLE.read_bytes()
    assert cw("decide", "L29", "--verdict", "intentional", "--note", "x", "--store", store)[0] == 0
    assert cw("apply", "L14", "--formula", "I14*28000*1.15*G14", "--store", store)[0] == 0
    assert (data / "el-paso.cells.json").read_bytes() != package_before  # apply wrote the demo's own copy
    assert EXAMPLE.read_bytes() == package_before  # never the package
    code, out, _ = cw("reset-demo", "--store", store, "--json")
    assert code == 0 and json.loads(out)["decisions"] == 0 and json.loads(out)["edits"] == 0
    assert (data / "el-paso.cells.json").read_bytes() == package_before
    assert json.loads(cw("decisions", "--store", store, "--json")[1])["decisions"] == []
    assert json.loads(cw("history", "--store", store, "--json")[1])["edits"] == []
    impact = json.loads(cw("impact", "L14", "--store", store, "--json")[1])
    n32 = next(t for t in impact["totals"] if t["key"].endswith("!N32"))
    assert round(n32["value"]) == 24_832_154


def test_reset_demo_refuses_a_store_that_is_not_the_demo(tmp_path):
    fixture = ROOT / "tests" / "fixtures" / "smells.cells.json"
    store = tmp_path / "mine"
    assert cw("load", str(fixture), "--store", str(store))[0] == 0
    before = tree_hash(store)
    code, out, _ = cw("reset-demo", "--store", str(store), "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "usage"
    assert tree_hash(store) == before


@pytest.mark.skipif(os.name == "nt", reason="the demo script is bash; on Windows `bash` may be WSL, without this Python")
def test_run_demo_script_is_the_end_to_end_test():
    before = tree_hash(ROOT / "cellwise" / "examples", ROOT / "data")
    p = subprocess.run(["bash", str(ROOT / "demo" / "run_demo.sh")], capture_output=True, text=True, cwd=ROOT,
                       env={**os.environ, "PYTHON": sys.executable}, timeout=300)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.strip().splitlines()[-1] == "DEMO OK"
    assert sum(line.startswith("ok ") for line in p.stdout.splitlines()) == 9
    assert tree_hash(ROOT / "cellwise" / "examples", ROOT / "data") == before


def test_doctor_reports_without_leaking_the_key():
    secret = "-".join(["sk", "ant", "test", "0123456789abcdef"])  # a fake key, built so scanners don't flag this file
    code, out, _ = cw("doctor", "--json", env={"ANTHROPIC_API_KEY": secret})
    d = json.loads(out)
    assert code == 0 and d["python_ok"] is True and d["relate_db"] == "1.4.0"
    assert d["anthropic_key_set"] is True and d["demo_store"] == "fresh"
    assert "relate_cli" in d and "mcp" in d
    code, out, err = cw("doctor", env={"ANTHROPIC_API_KEY": secret})
    assert secret[:12] not in out + err and secret[-8:] not in out + err


def test_an_unused_input_is_not_called_a_total():
    code, out, _ = cw("impact", "I29", "--store", str(DEMO_STORE))
    assert code == 0 and "no formula reads this cell" in out and "final total" not in out
    code, out, _ = cw("impact", "N32", "--store", str(DEMO_STORE))
    assert code == 0 and "this is a final total" in out


def test_a_fresh_clone_can_open_the_demo_store(tmp_path):
    """Only git-tracked files reach a judge; Relate needs its marker files to open the store."""
    tracked = subprocess.run(["git", "ls-files", "data/el-paso", "data/el-paso.cells.json"], capture_output=True, text=True, cwd=ROOT,
                             check=True).stdout.split()
    assert "data/el-paso/wal/.cypherlite.lock" in tracked
    for rel in tracked:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    with Store(tmp_path / "data" / "el-paso", read_only=True) as s:
        assert s.counts()["cells"] == 71
    code, out, _ = cw("impact", "L14", "--store", str(tmp_path / "data" / "el-paso"), "--json")
    assert code == 0 and json.loads(out)["cell"]["label"].startswith("Sta. #4")
