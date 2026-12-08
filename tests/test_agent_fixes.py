"""What the agent eval's run 1 found (eval/AMENDMENT-1.md): previews that never get applied, no way to ask
what feeds a cell, and Cypher that silently matches nothing."""
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cellwise import api, cypher_guard
from cellwise.graph import Store
from cellwise.ingest import load_any
from cellwise.mcp_server import build_server

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture
def store(tmp_path):
    book = tmp_path / "el-paso.cells.json"
    book.write_bytes(EXAMPLE.read_bytes())
    with Store(tmp_path / "g") as s:
        s.load(load_any(book), source=book)
    return tmp_path / "g"


def call(store, name, **args):
    res = asyncio.run(build_server(store).call_tool(name, args))
    return json.loads(res.content[0].text)


def test_impact_upstream_lists_every_cell_feeding_a_total(store):
    with api.open_store(store) as s:
        out = api.impact(s, "N32", direction="upstream")
        truth = s.distances(f"{S}!N32")["upstream"]
    assert out["direction"] == "upstream" and out["total_count"] == len(truth) > 10
    assert {f["key"]: f["hops"] for f in out["feeders"]} == truth
    assert all(f["label"] for f in out["feeders"])


def test_impact_downstream_is_unchanged_by_default(store):
    with api.open_store(store) as s:
        out = api.impact(s, "L17")
    assert out["direction"] == "downstream" and {t["key"] for t in out["totals"]} == {f"{S}!N32", f"{S}!L32"}


def test_a_bad_direction_is_a_usage_error(store):
    with api.open_store(store) as s, pytest.raises(api.ApiError) as e:
        api.impact(s, "N32", direction="sideways")
    assert e.value.kind == "usage"


def test_the_mcp_impact_tool_goes_upstream(store):
    out = call(store, "impact", cell="N32", direction="upstream")
    assert out["total_count"] == len(out["feeders"]) and not out["truncated"]
    tools = {t.name: t for t in asyncio.run(build_server(store).list_tools())}
    assert "upstream" in tools["impact"].description and "direction" in tools["impact"].input_schema["properties"]


def test_the_cli_goes_upstream(store):
    p = subprocess.run([sys.executable, "-m", "cellwise", "impact", "N32", "--upstream", "--store", str(store),
                        "--json"], capture_output=True, text=True, cwd=ROOT)
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["direction"] == "upstream"
    human = subprocess.run([sys.executable, "-m", "cellwise", "impact", "N32", "--upstream", "--store", str(store)],
                           capture_output=True, text=True, cwd=ROOT).stdout
    assert "fed by" in human and "L14" in human


def test_a_preview_says_nothing_was_written_and_how_to_apply(store):
    out = call(store, "simulate_edit", cell="L17", value=550000)
    assert out["written"] is False and "apply_edit" in out["note"]
    tools = {t.name: t for t in asyncio.run(build_server(store).list_tools())}
    assert "nothing is written" in tools["simulate_edit"].description.lower()
    assert "apply_edit" in tools["simulate_edit"].description


def test_the_suggested_queries_run_as_written():
    assert "$" not in cypher_guard.RECIPE and "{key: 'Sheet!A1'}" in cypher_guard.RECIPE


def test_an_unknown_property_is_named_not_silently_empty(store):
    with api.open_store(store) as s:
        out = api.read_cypher(s, f"MATCH (c:Cell {{id: '{S}!N32'}}) RETURN c.id AS cell")
        ok = api.read_cypher(s, f"MATCH (c:Cell {{key: '{S}!N32'}}) RETURN c.key AS cell, c.num AS value")
        mapped = api.read_cypher(s, "MATCH (c:Cell) RETURN {cell: c.key} AS m LIMIT 1")
    kinds = [w["kind"] for w in out["warnings"]]
    assert "unknown_property" in kinds and out["warnings"][0]["properties"] == ["id"]
    assert "Cell.id" in out["warnings"][0]["message"] and "{key: 'Sheet!A1'}" in out["warnings"][0]["message"]
    assert ok["warnings"] == [] and len(ok["rows"]) == 1
    assert mapped["warnings"] == []  # a map key in RETURN is not a property


def test_properties_are_checked_per_label_including_ones_not_yet_written(store):
    with api.open_store(store) as s:  # no decisions recorded yet, but verdict is a Decision property
        fine = api.read_cypher(s, "MATCH (c:Cell)-[:ABOUT]-(d:Decision) RETURN c.key, d.verdict, d.id")
        typo = api.read_cypher(s, "MATCH (d:Decision) RETURN d.colour")
        cell_id = api.read_cypher(s, "MATCH (c:Cell) WHERE c.id = 'x' RETURN c.key")
    assert fine["warnings"] == []
    assert typo["warnings"][0]["properties"] == ["colour"]
    assert cell_id["warnings"][0]["properties"] == ["id"]  # id exists on Decision and Edit, never on Cell
