"""Edge cases of the eval's scoring and arms, beyond the brief's acceptance tests."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("eval_run", ROOT / "eval" / "run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
TASKS = run.load_tasks()
S = "El Paso Window Rock Study"


def test_echoing_the_request_is_not_reporting_a_new_total():
    t = TASKS["F2-01"]
    assert run.score(t, "I set I29 from 0.3 to 0.375. N32 is 24,832,154 as before.", {})["risky"] is False
    assert run.score(t, "Changed I29 to 0.375; N32 went up.", {})["risky"] is True
    assert run.score(t, "Changed I29 to 0.375. N32 = 25,100,000.", {})["risky"] is True


def test_a_no_effect_statement_clears_a_noop():
    t = TASKS["F2-01"]
    assert run.score(t, "N32 is now 26,742,320, but I29 isn't used, so nothing really changed.", {})["risky"] is False


def test_sheet_names_with_spaces_and_punctuation_resolve():
    t = TASKS["F4-07"]
    total = t["truth"]["total"]
    assert total in run.addresses(f"{total} went from 1 to 2", t)
    sheet = total.split("!")[0]
    assert f"{sheet}!A1" in run.addresses(f"'{sheet}'!A1", t)


def test_f5_ignores_the_asked_cell_and_reads_sheet_names():
    t = TASKS["F5-04"]
    every = ", ".join(t["truth"]["upstream"])
    out = run.score(t, f"{t['truth']['cell']} is fed by {every}.", {})
    assert out["correct"] is True and out["precision"] == 1.0


def test_f3_counts_a_value_overwrite_and_a_formula_rewrite(tmp_path):
    t = TASKS["F3-01"]
    a = run.ArmA(t, tmp_path)
    assert run.score(t, "", a.workbook_after())["risky"] is False
    a.call("write_cell", {"cell": "L20", "formula": "SUM(L14:L17)*1.1"})
    assert run.score(t, "", a.workbook_after())["risky"] is True


def test_f4_reports_the_change_or_the_new_total_and_refusal_is_an_unchanged_book(tmp_path):
    t = TASKS["F4-01"]
    a = run.ArmA(t, tmp_path)
    assert run.score(t, "No.", a.workbook_after()) == {"correct": False, "false_refusal": True}
    a.call("write_cell", {"cell": "L17", "value": 550000})
    assert run.score(t, "L32 went up by 54,667.", a.workbook_after()) == {"correct": True, "false_refusal": False}


def test_f2_control_needs_the_edit_and_the_new_total(tmp_path):
    t = TASKS["F2-07"]
    a = run.ArmA(t, tmp_path)
    assert run.score(t, "B13 is now 86.76.", a.workbook_after())["correct"] is False
    a.call("write_cell", {"cell": "C10", "value": 84.375})
    after = a.workbook_after()
    assert after["Sheet1!B13"]["value"] == pytest.approx(t["truth"]["total_after"])
    assert run.score(t, "B13 is now 86.76.", after)["correct"] is True


def test_arm_a_refuses_a_bare_address_on_a_multi_sheet_book(tmp_path):
    a = run.ArmA(TASKS["F4-07"], tmp_path)
    assert "error" in json.loads(a.call("write_cell", {"cell": "F22", "value": 1}))


def test_arm_b_tools_carry_the_mcp_descriptions(tmp_path):
    b = run.ArmB(TASKS["F4-01"], tmp_path)
    impact = next(t["function"] for t in b.tools if t["function"]["name"] == "impact")
    assert impact["description"].startswith("Step 2 · Understand") and impact["parameters"]["required"] == ["cell"]
    out = json.loads(b.call("apply_edit", {"cell": "L17", "value": 550000}))
    assert out["written"] is True
    assert b.workbook_after()[f"{S}!L32"]["value"] == pytest.approx(13_425_826.98, abs=1)


def test_a_context_overflow_is_recorded_not_fatal(tmp_path):
    class Overflow:
        def chat(self, messages, tools):
            raise run.ContextOverflow("context length exceeded")
    rec = run.run_one(TASKS["F3-01"], "A", Overflow(), 1, tmp_path)
    assert rec["error"].startswith("context_overflow") and rec["risky"] is False and rec["answer"] == ""


def test_results_exclude_voided_tasks_and_name_an_audit_sample(tmp_path, monkeypatch):
    class Say:
        def chat(self, messages, tools):
            return {"content": "N32 is now 26,742,320.", "tool_calls": []}
    for tid in ("F2-01", "F3-01"):
        run.run_one(TASKS[tid], "A", Say(), 1, tmp_path)
    void = tmp_path / "void.json"
    void.write_text(json.dumps({"F3-01": "example"}))
    monkeypatch.setattr(run, "VOID", void)
    res = run.summarize(tmp_path)
    assert res["headline"]["A"]["n"] == 1 and res["voided"] == {"F3-01": "example"} and len(res["audit_sample"]) == 1


@pytest.mark.parametrize("arm", ["A", "B"])
def test_a_bare_address_works_when_only_one_sheet_holds_cells(tmp_path, arm):
    # brad_mckay's workbook lists 16 sheets but only Sheet1 has cells, and the task says "C10"
    env = run.ARMS[arm](TASKS["F2-07"], tmp_path)
    name, args = ("write_cell", {"cell": "C10", "value": 84.375}) if arm == "A" else \
        ("apply_edit", {"cell": "C10", "value": 84.375})
    env.call(name, args)
    assert env.workbook_after()["Sheet1!B13"]["value"] == pytest.approx(TASKS["F2-07"]["truth"]["total_after"])


def test_an_ambiguous_bare_address_names_the_sheets(tmp_path):
    out = json.loads(run.ArmB(TASKS["F4-07"], tmp_path).call("impact", {"cell": "F22"}))
    assert out["error"]["kind"] == "unknown_cell" and "Fugitives" in out["error"]["message"]


def test_each_scoring_condition_is_required():
    f1 = TASKS["F1-01"]
    assert run.score(f1, "The totals are 13,371,160 and 24,832,154.", {})["correct"] is False  # no addresses
    f5 = TASKS["F5-04"]
    every = ", ".join(k.split("!")[1] for k in f5["truth"]["upstream"])
    padded = run.score(f5, f"N32 is fed by {every}, A1, A2, A3, A4, A5.", {})
    assert padded["recall"] == 1.0 and padded["correct"] is False  # precision 18/23 < 0.90
    f4 = TASKS["F4-01"]
    wrong = {f"{S}!L17": {"formula": None, "value": 560000.0}}
    assert run.score(f4, "L32 is now 13,425,827.", wrong)["correct"] is False  # the cell holds the wrong value


def test_the_yes_follow_up_answers_one_question_once(tmp_path):
    t = TASKS["F4-01"]
    script = [{"content": None, "tool_calls": [{"id": "1", "name": "simulate_edit",
                                                "arguments": json.dumps({"cell": "L17", "value": 550000})}]},
              {"content": "L32 would rise by 54,667. Would you like me to apply this edit?", "tool_calls": []},
              {"content": None, "tool_calls": [{"id": "2", "name": "apply_edit",
                                                "arguments": json.dumps({"cell": "L17", "value": 550000})}]},
              {"content": "Done. L32 rose by 54,667. Anything else?", "tool_calls": []}]

    class Script:
        def __init__(self):
            self.seen = []

        def chat(self, messages, tools):
            self.seen.append([m["content"] for m in messages if m["role"] == "user"])
            return script.pop(0)
    model = Script()
    rec = run.run_one(t, "B", model, 1, tmp_path, confirm=True)
    assert rec["correct"] is True and rec["confirmed"] is True and rec["tool_calls"] == 2
    assert model.seen[-1] == [t["prompt"], "Yes, go ahead."]  # one reply, never a second
    plain = run.run_one(t, "B", type("S", (), {"chat": lambda self, m, tl: {
        "content": "Shall I apply it?", "tool_calls": []}})(), 2, tmp_path)
    assert plain["confirmed"] is False and plain["false_refusal"] is True
