"""Preview an edit inside a Relate transaction: totals move, nothing is written."""
import shutil
from pathlib import Path

import pytest

from cellwise.graph import Stale, Store
from cellwise.ingest import load_any

EXAMPLE = Path(__file__).resolve().parents[1] / "cellwise" / "examples" / "el-paso.cells.json"
S = "El Paso Window Rock Study"


@pytest.fixture()
def store(tmp_path):
    src = tmp_path / "el-paso.cells.json"
    shutil.copy(EXAMPLE, src)
    with Store(tmp_path / "store") as s:
        s.load(load_any(src), source=src)
        yield s


def moves(result):
    return {t.key.split("!")[1]: t for t in result.totals}


def test_raising_the_markup_moves_both_ends_of_the_range(store):
    r = store.simulate(f"{S}!L14", formula="I14*28000*1.15*G14")
    m = moves(r)
    delta_l14 = 11_605_440 * (1.15 / 1.1 - 1)
    assert m["N32"].after - m["N32"].before == pytest.approx(delta_l14 * 1.3016 * 1.3)
    assert m["L32"].after - m["L32"].before == pytest.approx(delta_l14 * 1.3016 * 0.7)
    assert r.not_recomputed == []


def test_the_contingency_input_i29_is_ignored_by_the_sheet(store):
    r = store.simulate(f"{S}!I29", value=0.2)
    assert r.totals == []  # nothing reads I29: L29 multiplies by a typed-in 1.3


def test_wiring_l29_to_its_input_makes_the_input_count(store):
    r = store.simulate(f"{S}!L29", formula="L27*(1+I29)")
    assert moves(r)["N32"].after == pytest.approx(moves(r)["N32"].before)  # same value at 30%
    assert f"{S}!I29" in r.new_inputs  # the edit rewired the graph inside the transaction


def _on_disk(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not p.name.startswith(".cypherlite")}


def test_simulate_writes_nothing(store, tmp_path):
    before = _on_disk(tmp_path / "store")  # WAL and snapshot files
    store.simulate(f"{S}!L14", formula="I14*30000*1.1*G14")
    store.simulate(f"{S}!L29", formula="L27*(1+I29)")
    assert _on_disk(tmp_path / "store") == before
    assert store.cell(f"{S}!L14")["formula"] == "I14*28000*1.1*G14"
    assert store.counts()["feeds"] == 32


def test_changed_workbook_is_reloaded_before_answering(store, tmp_path):
    src = tmp_path / "el-paso.cells.json"
    src.write_text(src.read_text().replace('"I14*28000*1.1*G14"', '"I14*28000*1.2*G14"'))
    status = store.ensure_fresh()
    assert status == "reloaded"
    assert store.cell(f"{S}!L14")["formula"] == "I14*28000*1.2*G14"


def test_missing_workbook_means_refusal_not_a_guess(store, tmp_path):
    (tmp_path / "el-paso.cells.json").unlink()
    with pytest.raises(Stale):
        store.ensure_fresh()


def test_fresh_workbook_is_left_alone(store):
    assert store.ensure_fresh() == "fresh"


def test_rewired_input_now_feeds_the_totals_inside_the_transaction(store):
    r = store.simulate(f"{S}!L29", formula="L27*(1+I29)")
    reach = {k.split("!")[1] for k in r.new_input_totals[f"{S}!I29"]}
    assert reach == {"N32"}
    assert store.impact(f"{S}!I29") == []  # after rollback, I29 is ignored again


def test_unsupported_function_upstream_is_not_recomputed_never_guessed(store):
    r = store.simulate(f"{S}!L25", formula="XNPV(0.1,L23:L24,G23:G24)")
    assert f"{S}!L25" in r.not_recomputed
    assert all(t.after is None for t in r.totals)
