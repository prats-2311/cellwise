"""The MCP server: an agent asks, previews, gets blocked, and records a person's decision."""
import json
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"


class Client:
    def __init__(self, store):
        self.p = subprocess.Popen([sys.executable, "-m", "cellwise", "mcp", "--store", str(store)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, cwd=ROOT)
        self.lines, self.n = queue.Queue(), 0
        threading.Thread(target=lambda: [self.lines.put(l) for l in self.p.stdout], daemon=True).start()

    def send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def request(self, method, params=None):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}})
        while True:
            msg = json.loads(self.lines.get(timeout=30))
            if msg.get("id") == self.n:
                return msg

    def tool(self, name, **args):
        res = self.request("tools/call", {"name": name, "arguments": args})["result"]
        return res.get("isError", False), json.loads(res["content"][0]["text"])

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)


@pytest.fixture()
def client(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = tmp_path / "store"
    subprocess.run([sys.executable, "-m", "cellwise", "load", str(src), "--store", str(store)], check=True, cwd=ROOT)
    c = Client(store)
    init = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "test", "version": "0"}})
    assert init["result"]["serverInfo"]["name"] == "cellwise"
    c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    yield c, src
    c.close()


def test_exactly_five_tools(client):
    c, _ = client
    names = sorted(t["name"] for t in c.request("tools/list")["result"]["tools"])
    assert names == ["apply_edit", "checked_cypher", "decide", "drivers", "impact", "problems", "report", "simulate_edit"]


def test_impact_matches_the_cli(client):
    c, _ = client
    err, out = c.tool("impact", cell="L14")
    assert not err
    n32 = next(t for t in out["totals"] if t["key"].endswith("!N32"))
    assert n32["label"] == "Cost Range" and round(n32["value"]) == 24_832_154


def test_the_agent_journey(client):
    c, src = client
    err, out = c.tool("simulate_edit", cell="L29", formula="L27*(1+I29)")
    assert not err and out["written"] is False
    err, out = c.tool("decide", cell="L29", verdict="intentional", note="30% range agreed")
    assert not err
    before = src.read_bytes()
    err, out = c.tool("apply_edit", cell="L29", formula="L27*(1+I29)")
    assert err and out["error"]["kind"] == "blocked_by_decision"
    assert src.read_bytes() == before
    err, out = c.tool("apply_edit", cell="L29", formula="L27*(1+I29)", override_reason="the person agreed")
    assert not err and out["written"] is True


def test_errors_come_back_as_tool_errors_and_the_server_survives(client):
    c, _ = client
    err, out = c.tool("impact", cell="ZZ999")
    assert err and out["error"]["kind"] == "unknown_cell"
    err, out = c.tool("problems")
    assert not err and out["counts"]["input_ignored"] == 2


def test_server_does_not_hold_the_store_open(client, tmp_path):
    c, src = client
    c.tool("impact", cell="L14")
    # while the server is idle, the CLI can still write to the same store
    p = subprocess.run([sys.executable, "-m", "cellwise", "decide", "L14", "--verdict", "accidental",
                        "--note", "x", "--store", str(tmp_path / "store")], cwd=ROOT, capture_output=True)
    assert p.returncode == 0, p.stderr


def test_mcp_records_agent_by_and_handles_stale_or_usage_errors(client, tmp_path):
    c, src = client
    err, out = c.tool("decide", cell="I29", verdict="accidental", note="person said fix it")
    assert not err and out["by"] == "agent (relayed)"

    err, out = c.tool("apply_edit", cell="I29", value=0.25)
    assert not err and out["written"] is True

    p = subprocess.run([sys.executable, "-m", "cellwise", "history", "--store", str(tmp_path / "store"), "--json"],
                       cwd=ROOT, capture_output=True, text=True, check=True)
    edits = json.loads(p.stdout)["edits"]
    assert edits[-1]["by"] == "agent" and edits[-1]["after_value"] == 0.25

    err, out = c.tool("simulate_edit", cell="L14", value=1, formula="2")
    assert err and out["error"]["kind"] == "usage"

    src.unlink()
    err, out = c.tool("impact", cell="L14")
    assert err and out["error"]["kind"] == "stale_graph"


def test_mcp_unloaded_store_returns_no_graph_tool_error(tmp_path):
    missing = tmp_path / "never-loaded"
    c = Client(missing)
    try:
        init = c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "0"}})
        assert init["result"]["serverInfo"]["name"] == "cellwise"
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        err, out = c.tool("problems")
        assert err and out["error"]["kind"] == "no_graph"
        assert not missing.exists()
    finally:
        c.close()


def test_blocked_error_tells_the_agent_who_decided_and_why(client):
    c, _ = client
    c.tool("decide", cell="L29", verdict="intentional", note="30% range agreed")
    err, out = c.tool("apply_edit", cell="L29", formula="L27*(1+I29)")
    assert err and out["error"]["decision"]["note"] == "30% range agreed"
    assert out["error"]["decision"]["verdict"] == "intentional"


def test_unexpected_errors_come_back_as_json_and_the_server_survives(client):
    c, src = client
    src.unlink()
    src.mkdir()  # the workbook path now holds a folder: reading it raises, not an ApiError
    err, out = c.tool("impact", cell="L14")
    assert err and out["error"]["kind"] == "runtime_error" and out["error"]["exit_code"] == 1
    src.rmdir()
    err, out = c.tool("impact", cell="L14")
    assert err and out["error"]["kind"] == "stale_graph"  # still answering
