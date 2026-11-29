#!/usr/bin/env python3
"""Claude Code PreToolUse hook: agents may not write a workbook or the Cellwise graph directly.

Every spreadsheet edit goes through Cellwise (apply_edit / `cellwise apply`), which previews the totals,
honours people's decisions and records the edit. Exit code 2 blocks the tool call and shows stderr to the
agent. Standard library only, so it runs on any Python 3 without the project's environment.
A guardrail, not a sandbox: a command that hides its target can get past the Bash check.
"""
from __future__ import annotations

import json
import re
import sys

WORKBOOK = re.compile(r"\.(xlsx|xlsm|xls|cells\.json)\b", re.IGNORECASE)
GRAPH_STORE = re.compile(r"(^|[\s/'\"])data/el-paso/")
# Bash commands that write: redirection, copy/move/delete, in-place edits, or a library save
WRITES = re.compile(
    r"(?<![<>&0-9])>{1,2}(?!&)|\b(cp|mv|rm|tee|truncate|dd|install|rsync)\b|\bsed\s+(-\S*\s+)*-i|"
    r"\.save\(|to_excel\(|xlsxwriter|write_bytes\(|write_text\(|open\([^)]*['\"]w"
)
CELLWISE = re.compile(r"^\s*(cellwise|python3?\s+-m\s+cellwise|\S*/python3?\s+-m\s+cellwise)\b")

MESSAGE = """Cellwise blocked a direct write to {target}.
Spreadsheet edits go through Cellwise, so the totals they move are previewed, people's decisions are
respected, and the edit is recorded:
  1. preview it with the simulate_edit tool (or `cellwise simulate CELL --formula F --store DIR`);
  2. apply it with the apply_edit tool (or `cellwise apply CELL --formula F --store DIR`).
If apply_edit is blocked by a person's decision, ask the person before passing an override reason."""


def _targets_workbook(path: str) -> bool:
    return bool(WORKBOOK.search(path) or GRAPH_STORE.search(path))


def check(event: dict) -> str | None:
    """The blocked target, or None to allow."""
    tool = event.get("tool_name", "")
    args = event.get("tool_input") or {}
    if tool in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        path = str(args.get("file_path") or args.get("notebook_path") or "")
        return path if _targets_workbook(path) else None
    if tool == "Bash":
        cmd = str(args.get("command") or "")
        if CELLWISE.match(cmd) or not WRITES.search(cmd):
            return None
        hit = WORKBOOK.search(cmd) or GRAPH_STORE.search(cmd)
        return f"a workbook or the graph (`{cmd.strip()[:80]}`)" if hit else None
    return None


def main() -> int:
    try:
        event = json.loads(sys.stdin.read())
    except (ValueError, OSError):
        return 0  # never block a session because the event couldn't be read
    target = check(event)
    if target is None:
        return 0
    print(MESSAGE.format(target=target), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
