"""Business evaluation tests: the PKR cost model, the daily advice and the evaluation report."""
import numpy as np
import pytest
import yaml

from ml.config import ROOT
from ml.evaluation.business import HOLD, SEND, CostModel, compare
from pipelines import evaluate
from pipelines import train as train_cli
from tests.test_models import _write_features


def test_cost_totals_from_params():
    c = CostModel.from_params(yaml.safe_load((ROOT / "params.yaml").read_text(encoding="utf-8"))["business"])
    assert c.hold_pkr == sum(c.hold_breakdown.values()) and c.stuck_pkr == sum(c.stuck_breakdown.values())
    assert c.stuck_pkr > c.hold_pkr                      # getting stuck must cost more than holding
    assert 0 < c.break_even < 1


def test_advice_compares_expected_costs():
    c = CostModel(hold_pkr=20_000, stuck_pkr=80_000, hold_breakdown={}, stuck_breakdown={})   # break-even 25%
    a = c.advise([0.10, 0.25, 0.40])
    assert a["advice"].tolist() == [SEND, SEND, HOLD]    # exactly at break-even, sending is not worse
    assert a["expected_cost_send_pkr"].tolist() == [8_000, 20_000, 32_000]


def test_replay_and_compare():
    c = CostModel(hold_pkr=10, stuck_pkr=40, hold_breakdown={}, stuck_breakdown={})
    fog = np.array([1, 1, 0, 0])
    r = c.replay(fog, hold=np.array([1, 0, 1, 0]))
    assert (r["holds"], r["unnecessary_holds"], r["times_stuck"], r["cost_pkr"]) == (2, 1, 1, 60)
    t = compare(c, fog, {"model": np.array([1, 0, 1, 0])})
    assert t.loc["Always send (no forecast)", "cost_pkr"] == 80 and t.loc["Perfect forecast", "cost_pkr"] == 20
    assert t.loc["model", "saved_vs_always_send"] == pytest.approx(0.25)
    assert t.loc["model", "share_of_possible_savings"] == pytest.approx(20 / 60)


def test_evaluation_report(data_dir, tmp_path):
    _write_features(data_dir)
    out = tmp_path / "out"
    assert train_cli.main(["--no-mlflow", "--out", str(out)]) == 0
    code = evaluate.main(["--out", str(out), "--no-fail"])
    assert code == 0
    report = (out / "reports" / "model_evaluation.md").read_text(encoding="utf-8")
    assert "Replay of the test winter" in report and "Acceptance criteria" in report
    assert (out / "reports" / "business_metrics.json").exists()
