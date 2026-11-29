"""The pre-edit hook: agents can't write a workbook or the graph directly; they're sent to apply_edit."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hooks" / "pre_edit.py"


def run(tool, **tool_input):
    event = {"session_id": "t", "hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True,
                       cwd=ROOT, timeout=10)
    return p.returncode, p.stderr


@pytest.mark.parametrize("tool,args", [
    ("Write", {"file_path": str(ROOT / "data" / "el-paso.cells.json"), "content": "{}"}),
    ("Edit", {"file_path": "data/el-paso.cells.json", "old_string": "1.3", "new_string": "1.35"}),
    ("MultiEdit", {"file_path": "/tmp/budget.XLSX", "edits": []}),
    ("Write", {"file_path": "data/el-paso/graph.json", "content": "{}"}),
    ("Bash", {"command": "cp new.xlsx data/budget.xlsx"}),
    ("Bash", {"command": "echo '{}' > data/el-paso.cells.json"}),
    ("Bash", {"command": "sed -i '' 's/1.3/1.35/' data/el-paso.cells.json"}),
    ("Bash", {"command": "python -c \"import openpyxl; wb = openpyxl.load_workbook('b.xlsx'); wb.save('b.xlsx')\""}),
    ("Bash", {"command": "python3 - <<'EOF'\nimport pandas as pd\npd.DataFrame().to_excel('out.xlsx')\nEOF"}),
    ("Bash", {"command": "rm data/el-paso/manifest.json"}),
])
def test_direct_writes_are_blocked_and_the_agent_is_sent_to_apply_edit(tool, args):
    code, err = run(tool, **args)
    assert code == 2
    assert "apply_edit" in err and "simulate_edit" in err and "cellwise apply" in err


@pytest.mark.parametrize("tool,args", [
    ("Edit", {"file_path": "README.md", "old_string": "a", "new_string": "b"}),
    ("Write", {"file_path": "notes/budget-plan.md", "content": "xlsx thoughts"}),
    ("Bash", {"command": "cat data/el-paso.cells.json | head"}),
    ("Bash", {"command": "ls data/*.xlsx"}),
    ("Bash", {"command": "python -m cellwise apply L14 --formula 'I14*28000*1.15*G14' --store data/el-paso"}),
    ("Bash", {"command": "cellwise simulate L29 --formula \"L27*(1+I29)\" --store data/el-paso --json"}),
    ("Bash", {"command": "cellwise reset-demo"}),
    ("Bash", {"command": "git diff data/el-paso.cells.json"}),
    ("Bash", {"command": "pytest -q > test-output.txt"}),
])
def test_everything_else_passes(tool, args):
    assert run(tool, **args)[0] == 0


def test_a_broken_event_never_blocks_the_session():
    p = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True, timeout=10)
    assert p.returncode == 0


def test_the_project_registers_the_hook():
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text())
    (entry,) = settings["hooks"]["PreToolUse"]
    assert set(entry["matcher"].split("|")) >= {"Write", "Edit", "MultiEdit", "Bash"}
    assert "hooks/pre_edit.py" in entry["hooks"][0]["command"]


def test_agents_get_cellwise_and_raw_read_only_relate_on_the_same_graph():
    servers = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]
    assert servers["cellwise"]["args"][-2:] == ["--store", "data/el-paso"]
    relate = servers["relate"]
    assert relate["command"] == "relate" and "--read-only=live" in relate["args"]  # live: sees Cellwise's writes
    assert relate["args"][relate["args"].index("--database") + 1] == "data/el-paso"
