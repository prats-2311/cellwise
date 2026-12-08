"""MCP stdio server exposing Cellwise's eight graph-backed operations via cellwise.api."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from cellwise import api
from cellwise.api import ApiError, BlockedByDecision

IMPACT_LIMIT = 50
RISKS_LIMIT = 25
REPORT_LIMIT = 10
DRIVERS_LIMIT = 50
UPSTREAM_LIMIT = 200


def _call(store_path: Path, fn: Callable[[], dict]) -> CallToolResult:
    try:
        with api.open_store(store_path) as s:
            payload = fn(s)
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload))])
    except ApiError as e:
        err = {"kind": e.kind, "message": e.message, "exit_code": e.exit_code}
        if isinstance(e, BlockedByDecision):
            err["decision"] = e.decision
        return CallToolResult(content=[TextContent(type="text", text=json.dumps({"error": err}))], is_error=True)
    except Exception as e:
        err = {"kind": "runtime_error", "message": f"{type(e).__name__}: {e}", "exit_code": 1}
        return CallToolResult(content=[TextContent(type="text", text=json.dumps({"error": err}))], is_error=True)


def build_server(store_path: str | Path) -> MCPServer:
    path = Path(store_path)
    mcp = MCPServer("cellwise")

    @mcp.tool(
        description=(
            "Step 2 · Understand — Before editing any spreadsheet cell, call this: every final total the cell feeds, "
            "with the route (direction='downstream', the default). With direction='upstream': every cell that "
            "feeds this one, directly or indirectly, with its distance in steps. Cells are 'Sheet!A1', or 'A1' "
            f"for a one-sheet workbook. Returns at most {IMPACT_LIMIT} totals or {UPSTREAM_LIMIT} feeding cells; "
            "`truncated` says if more exist."
        ),
        structured_output=False,
    )
    def impact(cell: str, direction: str = "downstream") -> CallToolResult:
        limit = UPSTREAM_LIMIT if direction == "upstream" else IMPACT_LIMIT
        return _call(path, lambda s: api.impact(s, cell, limit=limit, direction=direction))

    @mcp.tool(
        description=(
            "Step 3 · Try — Preview an edit: the edit is applied inside a Relate transaction, totals are "
            "recomputed, then it is rolled back. Shows each total before and after. Nothing is written: when the "
            "user asked for this change, call apply_edit next to make it. To keep a projection for later, "
            "pass save_as (a name) and the person's note: it is saved as a scenario in the graph."
        ),
        structured_output=False,
    )
    def simulate_edit(cell: str, value: float | None = None, formula: str | None = None,
                      save_as: str | None = None, note: str | None = None) -> CallToolResult:
        def _run(s):
            out = api.simulate(s, cell, value=value, formula=formula)
            if save_as:
                out["scenario"] = api.save_scenario(s, cell, value=value, formula=formula, name=save_as,
                                                    note=note or "", by="agent (relayed)")
            return out

        return _call(path, _run)

    @mcp.tool(
        description=(
            "Step 1 · Find — List problems already in the workbook: inputs the sheet ignores, typed-in numbers "
            "on the way to a total, and formulas that break their neighbours' pattern, each with any "
            "decision a person recorded. The checks are named Cypher queries in vault/Smell. "
            f"Returns at most {RISKS_LIMIT} problems per kind; `truncated` says if more exist."
        ),
        structured_output=False,
    )
    def problems() -> CallToolResult:
        return _call(path, lambda s: api.risks(s, limit=RISKS_LIMIT))

    @mcp.tool(
        description=(
            "Step 5 · Apply — Make an edit the user asked for: writes the workbook and shows each total before "
            "and after. Blocked when a person marked the cell intentional: "
            "then ask the person, and only pass override_reason if they agree."
        ),
        structured_output=False,
    )
    def apply_edit(
        cell: str,
        value: float | None = None,
        formula: str | None = None,
        override_reason: str | None = None,
    ) -> CallToolResult:
        return _call(
            path,
            lambda s: api.apply(s, cell, value=value, formula=formula, override_reason=override_reason, by="agent"),
        )

    @mcp.tool(
        description=(
            "Step 4 · Decide — Record a person's verdict on a cell (intentional or accidental), with their reason. "
            "Only call this with the person's words, never your own judgement."
        ),
        structured_output=False,
    )
    def decide(cell: str, verdict: str, note: str) -> CallToolResult:
        return _call(path, lambda s: api.decide(s, cell, verdict, note, by="agent (relayed)"))

    @mcp.tool(
        description=(
            "Step 2 · Understand — Explain where a total comes from before you change or present it: its inputs, "
            "typed-in numbers, the decisions on it and every cell feeding it, open problems, "
            "and what changed when. Read-only."
        ),
        structured_output=False,
    )
    def report(total: str | None = None, since: str | None = None) -> CallToolResult:
        def _run(s):
            res = api.report(s, total=total, since=since)
            truncated = len(res["totals"]) > REPORT_LIMIT
            res["totals"] = res["totals"][:REPORT_LIMIT]
            res["truncated"] = truncated
            return res

        return _call(path, _run)

    @mcp.tool(
        description=(
            "Step 2 · Understand — Which assumptions decide a total: every input and every number typed into a formula "
            "upstream of it, each moved ±10% in a rolled-back Relate transaction, ranked by effect. Read-only."
        ),
        structured_output=False,
    )
    def drivers(total: str) -> CallToolResult:
        return _call(path, lambda s: api.drivers(s, total, limit=DRIVERS_LIMIT))

    @mcp.tool(
        description=(
            "Step 6 · Prove — Run your own read-only Cypher on the workbook graph, checked (unlike a raw read_cypher) (Cell nodes, FEEDS relationships, Decision "
            "nodes ABOUT cells). It is checked first: writes and unbounded FEEDS paths without SHORTEST are "
            "refused, and a step-limited path like -[:FEEDS*0..5]-> still runs but the answer names every cell "
            "it missed. Prefer impact, report and drivers when they answer the question."
        ),
        structured_output=False,
    )
    def checked_cypher(query: str) -> CallToolResult:
        return _call(path, lambda s: api.read_cypher(s, query))

    return mcp


def serve(store_path: str | Path) -> None:
    build_server(store_path).run(transport="stdio")
