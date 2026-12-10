"""cellwise audit: every workbook in a folder, findings as Relate vault nodes, human reviews kept."""
import importlib.util
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from cellwise.graph import load_smells, query_vault

ROOT = Path(__file__).resolve().parents[1]
VAULT = ROOT / "vault"
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
FIXTURE = ROOT / "tests" / "fixtures" / "smells.cells.json"
IGNORE = shutil.ignore_patterns(".relate", "*.lock", "*.writer", "log.md", "index.md", "Finding", "Workbook")


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


@pytest.fixture()
def corpus(tmp_path):
    d = tmp_path / "corpus"
    d.mkdir()
    shutil.copy(FIXTURE, d / "smells.cells.json")
    shutil.copy(EXAMPLE, d / "el-paso.cells.json")
    (d / "broken.cells.json").write_text("{not json")
    (d / "notes.txt").write_text("not a workbook")
    return d


@pytest.fixture()
def vault(tmp_path):
    v = tmp_path / "vault"
    shutil.copytree(VAULT, v, ignore=IGNORE)
    return v


def audit(corpus, *extra):
    code, out, err = cw("audit", str(corpus), "--json", *extra)
    assert code == 0, err
    return json.loads(out)


def test_audit_checks_every_workbook_and_survives_a_broken_one(corpus):
    r = audit(corpus)
    assert r["files"] == {"total": 3, "ok": 2, "load_error": 1, "risks_error": 0, "timeout": 0, "with_formulas": 2}
    assert r["counts"] == {"input_ignored": 7, "hardcoded_on_path": 23, "inconsistent_formula": 2, "near_miss_number": 1, "range_stops_short": 0}
    assert r["files_with"] == {"input_ignored": 2, "hardcoded_on_path": 2, "inconsistent_formula": 1, "near_miss_number": 1, "range_stops_short": 0}
    assert [w["file"] for w in r["workbooks"]] == ["broken.cells.json", "el-paso.cells.json", "smells.cells.json"]
    assert r["workbooks"][0]["status"] == "load_error" and r["workbooks"][0]["error"]
    assert r["relate_db"] == "1.4.0" and r["generated_by"] == "cellwise audit"


def test_findings_are_the_rare_kinds_with_stable_ids(corpus):
    first, second = audit(corpus), audit(corpus)
    assert {f["kind"] for f in first["findings"]} == {"input_ignored", "near_miss_number"}
    assert len(first["findings"]) == 8
    assert [f["id"] for f in first["findings"]] == [f["id"] for f in second["findings"]]
    j10 = next(f for f in first["findings"] if f["cell"] == "S!J10")
    assert j10["kind"] == "near_miss_number" and "0.5895" in j10["detail"]


def test_out_writes_results_and_a_summary(corpus, tmp_path):
    out = tmp_path / "audit" / "results.json"
    code, text, _ = cw("audit", str(corpus), "--out", str(out), "--source-note", "test corpus")
    assert code == 0 and "audited 3 workbooks" in text and "near_miss_number: 1 in 1 workbooks" in text
    assert json.loads(out.read_text())["source"]["note"] == "test corpus"
    summary = (out.parent / "summary.md").read_text()
    assert "S!J10" in summary and len(summary.splitlines()) <= 60


def test_findings_become_relate_nodes_linked_to_checks_and_workbooks(corpus, vault):
    audit(corpus, "--write-vault", str(vault))
    rows = query_vault(vault, "MATCH (f:Finding)-[:FOUND_BY]->(s:Smell) RETURN s.name AS smell, count(f) AS n")
    assert {r["smell"]: r["n"] for r in rows} == {"input-ignored": 7, "near-miss-number": 1}
    rows = query_vault(vault, "MATCH (f:Finding)-[:IN_WORKBOOK]->(w:Workbook) RETURN w.name AS wb, count(f) AS n")
    assert {r["wb"]: r["n"] for r in rows} == {"el-paso": 2, "smells": 6}
    (row,) = query_vault(vault, "MATCH (f:Finding {cell: 'S!J10'}) RETURN f.detail AS d, f.evidence_json AS e, f.review AS r")
    assert "0.5895" in row["d"] and json.loads(row["e"])["direction"] == "row" and row["r"] == "unreviewed"
    assert (vault / "Smell" / "near-miss-number.md").read_text() == (VAULT / "Smell" / "near-miss-number.md").read_text()


def test_rerunning_keeps_human_reviews_and_drops_only_unreviewed_stale_findings(corpus, vault):
    first = audit(corpus, "--write-vault", str(vault))
    j10 = next(f for f in first["findings"] if f["cell"] == "S!J10")
    path = vault / "Finding" / f"{j10['id']}.md"
    text = path.read_text()
    assert "review: unreviewed\n" in text and 'review_note: ""\n' in text
    path.write_text(text.replace("review: unreviewed", "review: true_problem")
                        .replace('review_note: ""', 'review_note: "typo confirmed"'))
    (corpus / "smells.cells.json").unlink()  # the workbook leaves the corpus
    audit(corpus, "--write-vault", str(vault))
    kept = {p.stem for p in (vault / "Finding").glob("*.md")}
    assert j10["id"] in kept  # reviewed: kept
    assert len(kept) == 1 + 2  # plus El Paso's two ignored inputs; the other unreviewed smells findings are gone
    (row,) = query_vault(vault, f"MATCH (f:Finding {{name: '{j10['id']}'}}) RETURN f.review AS r, f.review_note AS n")
    assert row == {"r": "true_problem", "n": "typo confirmed"}


def test_loading_the_checks_ignores_findings_and_stays_fast(vault):
    (vault / "Finding").mkdir()
    for i in range(300):
        (vault / "Finding" / f"f-{i:010x}.md").write_text(
            f'---\ntype: Finding\nname: f-{i:010x}\nkind: inconsistent_formula\nreview: unreviewed\nreview_note: ""\n---\nx\n')
    t = time.time()
    assert len(load_smells(vault)) == 5
    assert time.time() - t < 2


def test_a_tiny_timeout_is_recorded_not_fatal(corpus):
    r = audit(corpus, "--timeout", "0.01")
    assert r["files"]["timeout"] >= 2 and r["files"]["total"] == 3


def test_bad_folders_are_usage_errors(tmp_path):
    code, out, _ = cw("audit", str(tmp_path / "missing"), "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "usage"
    (tmp_path / "empty").mkdir()
    code, out, _ = cw("audit", str(tmp_path / "empty"), "--json")
    assert code == 2 and json.loads(out)["error"]["kind"] == "usage"


def test_fetch_takes_only_the_nuix_folder():
    spec = importlib.util.spec_from_file_location("fetch_enron", ROOT / "tools" / "fetch_enron.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    paths = ["nuix/b.xls", "edrm/secret.xls", "nuix/a.XLS", "nuix/readme.txt", "nuix_extra/c.xls",
             "artifacts/md5.lst", "nuix/sub/d.xls"]
    assert mod.select_paths(paths) == ["nuix/a.XLS", "nuix/b.xls", "nuix/sub/d.xls"]
