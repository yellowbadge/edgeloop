"""M4-05: the Validator's arithmetic, with hand-built return series so a PASS, REJECTED and
INCONCLUSIVE outcome can each be engineered exactly, independent of any real backtest."""

import pytest

from trader.domain import DataKind
from trader.validation.gates import Evidence, Gates, Guardrails, Improvement, evaluate
from trader.validation.metrics import ArmResult, compute, excess_pct, paired_diffs, trial_p_value, turnover

GATES = Gates(
    Evidence(min_oos_years=0.1, min_matured_decisions=5),
    Guardrails(max_drawdown_worsening_pp=2.0, max_turnover_ratio=1.0, min_stressed_excess_return_pct=0.0),
    Improvement(one_sided_confidence=0.95, materiality_margin_pct=0.0, min_point_estimate_pct=0.01),
    synthetic_only=True,
)


def _arm(returns, *, drawdown=0.05, nav=100_000_00, buy=10_000_00, sell=10_000_00):
    return ArmResult(tuple(returns), drawdown, nav, buy, sell)


def test_turnover_is_notional_over_mean_nav_over_years():
    arm = _arm([0.0] * 30, nav=100_000_00, buy=50_000_00, sell=50_000_00)
    assert turnover(arm, years=1.0) == pytest.approx(0.5)


def test_turnover_ratio_is_nan_when_the_champion_never_traded():
    champion = _arm([0.0] * 60, buy=0, sell=0)
    challenger = _arm([0.0] * 60, buy=10_000_00, sell=10_000_00)
    import math

    metrics = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=champion,
        challenger_base=challenger,
        champion_stress=champion,
        challenger_stress=challenger,
        oos_years=1.0,
        matured_decisions=50,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    assert math.isnan(metrics.turnover_ratio)
    verdict, failed = evaluate(metrics, GATES)
    assert "max_turnover_ratio" not in failed  # undefined turnover is skipped, never a false REJECT


def test_excess_pct_annualises_the_mean_daily_difference():
    diffs = [0.001] * 10
    assert excess_pct(diffs) == pytest.approx(100 * 252 * 0.001)


def test_paired_diffs_requires_equal_length_series():
    with pytest.raises(ValueError):
        paired_diffs(_arm([0.0] * 5), _arm([0.0] * 6))


def test_a_clearly_superior_challenger_passes():
    champion = _arm([0.0001] * 300, drawdown=0.05)
    challenger = _arm([0.0015] * 300, drawdown=0.04)  # strictly better every session, lower drawdown too
    metrics = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=champion,
        challenger_base=challenger,
        champion_stress=champion,
        challenger_stress=challenger,
        oos_years=1.2,
        matured_decisions=50,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    verdict, failed = evaluate(metrics, GATES)
    assert (verdict, failed) == ("PASSED", [])


def test_a_worse_drawdown_rejects_even_with_a_positive_point_estimate():
    champion = _arm([0.0005] * 300, drawdown=0.05)
    challenger = _arm([0.0020] * 300, drawdown=0.20)  # excess return positive, but drawdown far worse
    metrics = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=champion,
        challenger_base=challenger,
        champion_stress=champion,
        challenger_stress=challenger,
        oos_years=1.2,
        matured_decisions=50,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    verdict, failed = evaluate(metrics, GATES)
    assert verdict == "REJECTED"
    assert "max_drawdown_worsening_pp" in failed


def test_integrity_failure_rejects_before_any_statistic_is_consulted():
    champion = _arm([0.01] * 300)  # would otherwise be a trivial, perfect tie
    metrics = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=champion,
        challenger_base=champion,
        champion_stress=champion,
        challenger_stress=champion,
        oos_years=1.2,
        matured_decisions=50,
        leakage_findings=1,  # a leakage finding alone must REJECT, whatever the numbers say
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    verdict, failed = evaluate(metrics, GATES)
    assert (verdict, failed) == ("REJECTED", ["leakage"])


def test_insufficient_history_is_inconclusive_not_rejected():
    arm = _arm([0.01] * 10)
    metrics = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=arm,
        challenger_base=arm,
        champion_stress=arm,
        challenger_stress=arm,
        oos_years=0.01,  # far below the gate's minimum
        matured_decisions=2,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    verdict, failed = evaluate(metrics, GATES)
    assert verdict == "INCONCLUSIVE"
    assert set(failed) <= {"min_oos_years", "min_matured_decisions"}


def test_the_stress_arms_can_fail_the_guardrail_while_the_base_arms_look_fine():
    champion_base = _arm([0.0005] * 300)
    challenger_base = _arm([0.0020] * 300)  # looks good at base cost
    champion_stress = _arm([0.0005] * 300)
    challenger_stress = _arm([-0.0030] * 300)  # the same challenger loses money once stressed
    metrics = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=champion_base,
        challenger_base=challenger_base,
        champion_stress=champion_stress,
        challenger_stress=challenger_stress,
        oos_years=1.2,
        matured_decisions=50,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    verdict, failed = evaluate(metrics, GATES)
    assert verdict == "REJECTED"
    assert "min_stressed_excess_return_pct" in failed


def test_trial_p_value_is_reproducible_for_the_same_seed():
    champion = _arm([0.0001, -0.0002, 0.0003, 0.0001, -0.0001] * 20)
    challenger = _arm([0.0005, -0.0001, 0.0004, 0.0002, 0.0001] * 20)
    first = trial_p_value(challenger, champion, seed=7)
    second = trial_p_value(challenger, champion, seed=7)
    assert first == second
