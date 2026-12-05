"""Files for agents and judges: every command in them runs, links resolve, and nothing talks to a judge's AI."""
import json
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "AGENTS.md"
PERSUASION = re.compile(r"\b(score|scoring|prize|vote|winner|ignore (all|previous))\b", re.IGNORECASE)
LONG_RUNNING = ("cellwise web", "cellwise mcp")


def test_agents_md_has_every_section_in_order():
    text = AGENTS.read_text()
    heads = ["What Cellwise is", "The journey", "Run it", "Agents (MCP)", "Run it fully local",
             "Explore the graph yourself", "How Relate is used", "Data model", "Exit codes", "Where the evidence lives"]
    pos = [text.find(h) for h in heads]
    assert -1 not in pos and pos == sorted(pos), dict(zip(heads, pos))
    assert (ROOT / "CLAUDE.md").read_text().strip() == "See AGENTS.md."


def test_no_text_talks_to_a_judges_ai():
    for f in (AGENTS, ROOT / "llms.txt"):
        hit = PERSUASION.search(f.read_text())
        assert hit is None, (f.name, hit and hit.group(0))


def commands(text):
    for block in re.findall(r"```(?:bash|sh)\n(.*?)```", text, re.DOTALL):
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("cellwise ") and not line.startswith(LONG_RUNNING):
                yield line


def test_every_cellwise_command_in_agents_md_runs(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    shutil.copytree(ROOT / "data" / "el-paso", data / "el-paso", ignore=shutil.ignore_patterns("edits"))
    shutil.copy(ROOT / "data" / "el-paso.cells.json", data / "el-paso.cells.json")
    ran = 0
    for line in commands(AGENTS.read_text()):
        args = shlex.split(line)[1:]
        if "<" in line or "--store" not in line and args[0] in ("impact", "problems", "report", "drivers", "decide",
                                                                  "decisions", "history", "simulate", "apply", "cypher"):
            continue
        p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=tmp_path,
                           timeout=120)
        assert p.returncode in (0, 4), (line, p.stdout[-300:], p.stderr[-300:])  # 4: an apply blocked on purpose
        ran += 1
    assert ran >= 6


def test_llms_txt_links_resolve():
    text = (ROOT / "llms.txt").read_text()
    assert text.startswith("# Cellwise") and "\n> " in text
    links = re.findall(r"\]\(([^)]+)\)", text)
    assert len(links) >= 5
    for link in links:
        assert (ROOT / link).exists(), link


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(shutil.which("relate") is None, reason="relate CLI not installed")
def test_the_neo4j_browser_path_serves_the_graph(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    shutil.copytree(ROOT / "data" / "el-paso", data / "el-paso", ignore=shutil.ignore_patterns("edits"))
    http, bolt = free_port(), free_port()
    proc = subprocess.Popen(["relate", "serve", "--database", str(data / "el-paso"), "--bolt", str(bolt),
                             "--http", str(http), "--read-only=live", "--auth", "none"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        body = json.dumps({"statement": "MATCH (c:Cell) RETURN count(c) AS cells"}).encode()
        for _ in range(50):
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{http}/db/neo4j/query/v2", data=body,
                                             headers={"Content-Type": "application/json"})
                out = json.loads(urllib.request.urlopen(req, timeout=2).read())
                break
            except OSError:
                time.sleep(0.1)
        assert out["data"]["values"] == [[71]]
        assert not list(tmp_path.rglob("*.auth-token"))
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert "neo4j-browser" in (ROOT / "Makefile").read_text()


def test_doctor_and_demo_speak_to_a_regular_install(tmp_path):
    env_root = tmp_path / "outside"
    env_root.mkdir()
    code = ("import sys, cellwise.resources as r; r.checkout_root = lambda: None; "
            "from cellwise.cli import main; sys.exit(main(sys.argv[1:]))")
    p = subprocess.run([sys.executable, "-c", code, "doctor"], capture_output=True, text=True, cwd=env_root)
    assert p.returncode == 0 and "optional: demo store" in p.stdout and "✗ demo store" not in p.stdout
    p = subprocess.run([sys.executable, "-c", code, "demo"], capture_output=True, text=True, cwd=env_root)
    assert p.returncode == 0 and "cellwise reset-demo --store ./el-paso" in p.stdout
