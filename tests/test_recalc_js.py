"""The page's calculator (web/recalc.js) must agree with cellwise/recalc.py, which previews and the eval rely on."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cellwise.recalc import EvalError, Unsupported, evaluate

ROOT = Path(__file__).resolve().parents[1]
VALUES = {"S!A1": 10.0, "S!A2": 4.0, "S!A3": None, "S!A4": "text", "S!B1": 2.5, "T!C3": 7.0}
FORMULAS = ["A1+A2*B1", "(A1+A2)*B1", "SUM(A1:A4)", "AVERAGE(A1:A4)", "MIN(A1:B1)", "MAX(A1,A2,100)", "COUNT(A1:A4)",
            "ROUND(A1/3,2)", "ROUND(2.5,0)", "ROUND(-2.5,0)", "ABS(A2-A1)", "IF(A1>A2,A1,A2)", "IF(A1=10,\"yes\",\"no\")",
            "A1^2", "50%*A1", "-A1+A2", "T!C3*2", "SUMIF(A1:A2,\">5\")", "A1/0", "A1&\"x\"", "VLOOKUP(A1,A1:A2,2)",
            "Other!A1", "A1*1.3", "1.5E+3*A1"]


def py(f):
    try:
        return evaluate(f, "S", lambda s, a: VALUES.get(f"{s}!{a}"), {"S", "T"})
    except Unsupported:
        return "Unsupported"
    except EvalError:
        return "EvalError"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_page_computes_every_formula_as_python_does():
    script = (f"import {{ evaluate, Unsupported, EvalError }} from '{(ROOT / 'web' / 'recalc.js').as_uri()}';"
              f"const V = {json.dumps(VALUES)}; const F = {json.dumps(FORMULAS)};"
              "console.log(JSON.stringify(F.map((f) => { try { return evaluate(f, 'S', (s, a) => V[`${s}!${a}`] ?? null, new Set(['S', 'T'])); }"
              " catch (e) { if (e instanceof Unsupported) return 'Unsupported'; if (e instanceof EvalError) return 'EvalError'; throw e; } })));")
    p = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    for f, js in zip(FORMULAS, got):
        want = py(f)
        assert (js == pytest.approx(want) if isinstance(want, float) else js == want), (f, js, want)
