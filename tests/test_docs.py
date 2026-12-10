"""README.md and JUDGES.md: every cellwise command in them runs, and nothing in them talks to a judge's AI."""
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = [ROOT / "README.md", ROOT / "JUDGES.md"]
PERSUASION = re.compile(r"\b(score|scoring|prize|vote|winner|ignore (all|previous))\b", re.IGNORECASE)
CMD = re.compile(r"\.venv/bin/cellwise ([^`\n#]+)")


def test_every_cellwise_command_in_the_docs_runs(tmp_path):
    shutil.copytree(ROOT / "data", tmp_path / "data", ignore=shutil.ignore_patterns("edits", "cache"))
    shutil.copytree(ROOT / "eval" / "workbooks", tmp_path / "eval" / "workbooks")
    ran = 0
    for doc in DOCS:
        for m in CMD.finditer(doc.read_text()):
            args = shlex.split(m.group(1).strip())
            if args[0] in ("web", "mcp"):  # long-running servers
                continue
            p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True,
                               cwd=tmp_path, timeout=120)
            assert p.returncode in (0, 4), (doc.name, m.group(0), p.stdout[-300:], p.stderr[-300:])
            ran += 1
    assert ran >= 8


def test_the_docs_make_claims_not_appeals():
    for doc in DOCS:
        hit = PERSUASION.search(doc.read_text())
        assert hit is None, (doc.name, hit and hit.group(0))
