"""read_cypher: an agent's own Cypher, run read-only and checked for the traps that make it silently wrong."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise import api
from cellwise.graph import Store
from cellwise.ingest import load_any

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"
N32 = f"{S}!N32"

# The query a local model (Qwen3.6 35B A3B) wrote on 11-30: it stops at 5 steps and misses G14 and I14.
QWEN = ('MATCH (target:Cell {key: "El Paso Window Rock Study!N32"}) '
        'MATCH path = (c:Cell)-[:FEEDS*0..5]->(target) WITH DISTINCT c '
        'OPTIONAL MATCH (c)-[:ABOUT]-(d:Decision) '
        'RETURN c.key AS cell, c.formula AS formula, c.num AS value, d.verdict AS verdict ORDER BY c.key')


@pytest.fixture()
def wb(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    s = Store(tmp_path / "store")
    s.__enter__()
    s.load(load_any(src), source=src)
    yield s
    s.close()


def short(keys):
    return sorted(k.split("!")[-1] for k in keys)


def test_a_step_limited_query_still_answers_but_names_what_it_missed(wb):
    out = api.read_cypher(wb, QWEN)
    assert len(out["rows"]) == 17  # what the model saw (18 in the LM Studio store, where I29 was already wired in)
    (w,) = out["warnings"]
    assert w["kind"] == "bounded_path" and w["bound"] == 5
    assert short(out["missed"][N32]["upstream"]) == ["G14", "I14"]  # 6 steps away
    assert "SHORTEST 1" in out["recipe"] and "G14" in w["message"] and "I14" in w["message"]


@pytest.mark.parametrize("pattern", ["-[:FEEDS*..5]->", "-[:FEEDS*5]->", "-[r:FEEDS*1..5]->"])
def test_every_way_of_writing_a_step_limit_is_caught(wb, pattern):
    q = f'MATCH (c:Cell){pattern}(t:Cell {{key: "{N32}"}}) RETURN DISTINCT c.key AS k'
    (w,) = api.read_cypher(wb, q)["warnings"]
    assert w["kind"] == "bounded_path" and w["bound"] == 5


@pytest.mark.parametrize("q", [
    f'MATCH (c:Cell)-[:FEEDS*]->(t:Cell {{key: "{N32}"}}) RETURN c.key',
    f'MATCH (c:Cell)-[:FEEDS*1..]->(t:Cell {{key: "{N32}"}}) RETURN c.key',
    f'MATCH p = (c:Cell)-[:FEEDS]->+(t:Cell {{key: "{N32}"}}) RETURN c.key',
])
def test_unbounded_path_enumeration_is_refused_before_it_can_hang(wb, q):
    with pytest.raises(api.ApiError) as exc:
        api.read_cypher(wb, q)
    assert exc.value.kind == "unsafe_query" and exc.value.exit_code == 2 and "SHORTEST 1" in exc.value.message


def test_the_safe_form_passes_without_warnings(wb):
    q = f'MATCH p = SHORTEST 1 (c:Cell)-[:FEEDS]->+(t:Cell {{key: "{N32}"}}) RETURN DISTINCT c.key AS k'
    out = api.read_cypher(wb, q)
    assert out["warnings"] == [] and len(out["rows"]) == 18 and out["missed"] == {}  # all 18 upstream cells


@pytest.mark.parametrize("q", [
    f'MATCH (c:Cell {{key: "{S}!L29"}}) SET c.formula = "L27*2" RETURN c.key',
    "MATCH (d:Decision) DETACH DELETE d",
    "CREATE (:Cell {key: 'x'})",
])
def test_writes_are_refused(wb, q):
    with pytest.raises(api.ApiError) as exc:
        api.read_cypher(wb, q)
    assert exc.value.kind == "unsafe_query"


def test_keywords_inside_strings_are_not_mistaken_for_writes(wb):
    out = api.read_cypher(wb, "MATCH (c:Cell) WHERE c.text = 'SET point' OR c.text = 'CREATE' RETURN c.key AS k")
    assert out["warnings"] == [] and out["rows"] == []


def test_even_a_write_that_slips_past_the_checks_is_rolled_back(wb):
    before = wb.counts()
    wb.read_query("CREATE (:Cell {key: 'sneaky'}) RETURN 1 AS x")  # the safety net under the checks
    assert wb.counts() == before and not wb.has_cell("sneaky")


def test_ordinary_queries_pass_untouched(wb):
    out = api.read_cypher(wb, "MATCH (c:Cell) WHERE c.formula <> '' RETURN count(c) AS n")
    assert out["rows"] == [{"n": 15}] and out["warnings"] == [] and out["graph"]["workbook_sha"]


def cw(*args):
    p = subprocess.run([sys.executable, "-m", "cellwise", *args], capture_output=True, text=True, cwd=ROOT)
    return p.returncode, p.stdout, p.stderr


def test_cli_and_agent_tool(tmp_path):
    src = tmp_path / "wb.cells.json"
    shutil.copy(EXAMPLE, src)
    store = tmp_path / "store"
    cw("load", str(src), "--store", str(store))
    code, out, _ = cw("cypher", QWEN, "--store", str(store), "--json")
    assert code == 0 and json.loads(out)["warnings"][0]["kind"] == "bounded_path"
    code, out, _ = cw("cypher", QWEN, "--store", str(store))
    assert code == 0 and "missed 2 cells" in out and "G14" in out
    from test_mcp import Client
    c = Client(store)
    try:
        c.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "test", "version": "0"}})
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        names = sorted(t["name"] for t in c.request("tools/list")["result"]["tools"])
        assert "checked_cypher" in names and len(names) == 8  # not read_cypher: Relate's own MCP uses that name
        err, out = c.tool("checked_cypher", query=QWEN)
        assert not err and short(out["missed"][N32]["upstream"]) == ["G14", "I14"]
    finally:
        c.close()
