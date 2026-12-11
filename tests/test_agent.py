"""The in-browser model (Gemma 4) speaks a one-line JSON protocol; the page's parser must survive a small
model's habits: code fences, chatter around the JSON, thinking blocks, and plain prose answers."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def parse(text):
    js = (f"import {{ parseReply }} from '{(ROOT / 'web' / 'agent.js').as_uri()}';"
          f"console.log(JSON.stringify(parseReply({json.dumps(text)})));")
    p = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True, cwd=ROOT)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_a_tool_call_in_a_code_fence_with_chatter():
    out = parse('Sure, let me check.\n```json\n{"tool": "read_cypher", "args": {"query": "MATCH (n) RETURN count(n) AS n"}}\n```')
    assert out == {"tool": "read_cypher", "args": {"query": "MATCH (n) RETURN count(n) AS n"}}


def test_an_answer_and_a_thinking_block_is_dropped():
    assert parse('<think>hmm {"tool": "x"}</think>{"answer": "There are **4** files."}') == {"answer": "There are **4** files."}


def test_plain_prose_counts_as_the_answer():
    assert parse("The El Paso copies differ in five lines.") == {"answer": "The El Paso copies differ in five lines."}


def test_braces_inside_strings_do_not_break_it():
    out = parse('{"tool": "read_cypher", "args": {"query": "MATCH (c:Cell {key: \'a\'}) RETURN c"}}')
    assert out["args"]["query"] == "MATCH (c:Cell {key: 'a'}) RETURN c"


def test_the_answer_shape_chrome_is_held_to():
    assert parse('{"tool": "answer", "answer": "Four files."}') == {"answer": "Four files."}
