from dataclasses import replace
from pathlib import Path

import pytest

from trader.data.synthetic import generate
from trader.data.validation import validate
from trader.domain import DataKind
from trader.errors import GatesNotApproved
from trader.validation.gates import Metrics, evaluate, load_gates

CONFIGS = Path(__file__).resolve().parents[2] / "configs" / "experiments"
GOOD = Metrics(DataKind.SYNTHETIC, 0, 0, True, 2.0, 40, 0.0, 0.9, 3.0, 4.0, 1.0)


def test_synthetic_dataset_has_warnings_but_no_errors(synthetic):
    issues = validate(synthetic)
    assert not [i for i in issues if i.severity == "error"]
    assert {"MISSING_OPEN", "HALTED", "LATE_AVAILABILITY", "MISSING_BAR"} <= {i.code for i in issues}


def test_broken_data_is_blocked(synthetic):
    bar = synthetic.bars[0]
    broken = synthetic.model_copy(
        update={"bars": synthetic.bars + (bar.model_copy(update={"low": bar.high + 1}),)}
    )
    assert {"DUPLICATE_BAR", "OHLC_INCONSISTENT"} <= {i.code for i in validate(broken)}


@pytest.mark.parametrize("name", ["evaluation_gates.yaml"])
def test_real_gates_are_disabled_until_approved(name):
    with pytest.raises(GatesNotApproved):
        load_gates(CONFIGS / name)


@pytest.mark.parametrize(
    ("change", "verdict", "gate"),
    [
        ({}, "PASSED", None),
        ({"leakage_findings": 1}, "REJECTED", "leakage"),
        ({"risk_violations": 1}, "REJECTED", "risk_violations"),
        ({"reproduced": False}, "REJECTED", "reproduction"),
        ({"oos_years": 0.5}, "INCONCLUSIVE", "min_oos_years"),
        ({"matured_decisions": 19}, "INCONCLUSIVE", "min_matured_decisions"),
        ({"drawdown_worsening_pp": 1.1}, "REJECTED", "max_drawdown_worsening_pp"),
        ({"turnover_ratio": 1.01}, "REJECTED", "max_turnover_ratio"),
        ({"stressed_excess_return_pct": -0.1}, "REJECTED", "min_stressed_excess_return_pct"),
        ({"excess_lower_bound_pct": 0.0}, "INCONCLUSIVE", "materiality_margin_pct"),
        ({"excess_return_pct": 1.9}, "INCONCLUSIVE", "min_point_estimate_pct"),
    ],
)
def test_each_gate(change, verdict, gate):
    gates = load_gates(CONFIGS / "evaluation_gates.synthetic.yaml")
    result, failed = evaluate(replace(GOOD, **change), gates)
    assert result == verdict and (gate is None or gate in failed)


def test_synthetic_gates_cannot_judge_real_data():
    gates = load_gates(CONFIGS / "evaluation_gates.synthetic.yaml")
    with pytest.raises(GatesNotApproved):
        evaluate(replace(GOOD, data_kind=DataKind.IMPORTED), gates)


def test_generator_works_at_its_stated_minimum_size():
    data = generate(1, n_instruments=12, n_sessions=420)
    assert not [i for i in validate(data) if i.severity == "error"]
    for bad in ({"n_instruments": 11}, {"n_sessions": 419}):
        with pytest.raises(ValueError):
            generate(1, **bad)
