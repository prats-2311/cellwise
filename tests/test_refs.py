from cellwise.refs import parse_formula

SHEETS = {"Sheet1", "Other Sheet", "Sheet2"}


def refs(formula, sheet="Sheet1"):
    return parse_formula(formula, sheet, SHEETS)


def test_cell_refs_and_arithmetic_literals():
    p = refs("I14*28000*1.1*G14")
    assert p.refs == [("Sheet1", "I14"), ("Sheet1", "G14")]
    assert p.literals == [28000.0, 1.1]


def test_range_expands_to_every_cell():
    p = refs("SUM(L14:L17)")
    assert p.refs == [("Sheet1", f"L{r}") for r in range(14, 18)]
    assert p.literals == []


def test_absolute_and_cross_sheet_refs():
    p = refs("'Other Sheet'!B4+Sheet2!$C$5")
    assert p.refs == [("Other Sheet", "B4"), ("Sheet2", "C5")]


def test_function_arguments_are_not_hardcodes():
    assert refs("ROUND(A1,2)").literals == []


def test_string_literals_are_ignored():
    p = refs('"Q1 2001"&A1')
    assert p.literals == []
    assert p.refs == [("Sheet1", "A1")]


def test_unknown_sheet_refs_are_skipped_not_invented():
    p = refs("[1]Budget!A1+B2")
    assert p.refs == [("Sheet1", "B2")]


def test_huge_range_is_capped_and_flagged():
    p = refs("SUM(A1:Z100000)")
    assert p.capped is True
    assert p.refs == []


def test_function_names_are_not_cell_refs():
    # LOG10 looks like a cell address but is a function call
    p = refs("LOG10(A2)")
    assert p.refs == [("Sheet1", "A2")]
