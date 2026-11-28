from pathlib import Path

import pytest

from cellwise.ingest import load_cells_json
from cellwise.recalc import Unsupported, evaluate

EXAMPLE = Path(__file__).resolve().parents[1] / "cellwise" / "examples" / "el-paso.cells.json"


def ev(formula, values=None, sheet="S"):
    values = values or {}
    return evaluate(formula, sheet, lambda s, a: values.get(f"{s}!{a}"), {"S", "T"})


def test_arithmetic_and_precedence():
    assert ev("1+2*3") == 7
    assert ev("(1+2)*3") == 9
    assert ev("2^3*2") == 16
    assert ev("-2^2") == 4  # Excel: unary minus binds tighter than ^
    assert ev("50%*10") == 5
    assert ev("10/4") == 2.5


def test_refs_ranges_and_functions():
    vals = {"S!A1": 1, "S!A2": 2, "S!A3": 3, "T!B1": 10}
    assert ev("SUM(A1:A3)+T!B1", vals) == 16
    assert ev("ROUND(A1/A3,2)", vals) == 0.33
    assert ev("IF(A2>A1,A3,0)", vals) == 3
    assert ev("MAX(A1:A3)-MIN(A1:A3)", vals) == 2
    assert ev("AVERAGE(A1:A3)", vals) == 2
    assert ev("ABS(A1-A3)", vals) == 2
    assert ev("SUM(A1:A5)", vals) == 6  # empty cells count as 0 in SUM


def test_empty_ref_in_arithmetic_is_zero():
    assert ev("A9+1") == 1


def test_unsupported_function_is_reported_not_guessed():
    with pytest.raises(Unsupported):
        ev("XNPV(0.1,A1:A3,B1:B3)")


def test_every_el_paso_formula_recomputes_to_the_cached_excel_value():
    doc = load_cells_json(EXAMPLE)
    values = {k: c.value for k, c in doc.cells.items()}
    checked = 0
    for key, cell in doc.cells.items():
        if not cell.formula or not isinstance(cell.value, (int, float)):
            continue
        got = evaluate(cell.formula, cell.sheet, lambda s, a: values.get(f"{s}!{a}"), set(doc.sheets))
        assert got == pytest.approx(cell.value, rel=1e-9), key
        checked += 1
    assert checked == 15  # every numeric formula in the sheet
