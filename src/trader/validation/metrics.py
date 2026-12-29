"""M4-05: turns two paper-engine backtests (base and stress-cost) for a champion and a challenger
into the `Metrics` that `trader.validation.gates.evaluate` judges.

Pure arithmetic: no DB, no `paper` or `risk` import. The caller (`trader.orchestration.backtest` and
`trader.orchestration.learning_loop`) does the simulating and hands this module only the resulting
return series and notional totals.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import fmean

from trader.domain import DataKind
from trader.validation.bootstrap import lower_bound
from trader.validation.gates import Metrics
from trader.validation.protocol import p_value

SESSIONS_PER_YEAR = 252


@dataclass(frozen=True)
class ArmResult:
    """One strategy's paper-engine backtest over one evaluation window, at one cost assumption."""

    daily_returns: tuple[float, ...]  # one per session, aligned 1:1 with the paired arm
    max_drawdown: float  # the engine's own peak-to-trough NAV loss over the window
    mean_nav_paise: float
    buy_notional_paise: int
    sell_notional_paise: int


def turnover(arm: ArmResult, years: float) -> float:
    if arm.mean_nav_paise <= 0 or years <= 0:
        raise ValueError("mean NAV and the window length must be positive")
    return (arm.buy_notional_paise + arm.sell_notional_paise) / 2 / arm.mean_nav_paise / years


def paired_diffs(challenger: ArmResult, champion: ArmResult) -> list[float]:
    if len(challenger.daily_returns) != len(champion.daily_returns) or not challenger.daily_returns:
        raise ValueError("both arms must cover the same non-empty sessions")
    return [c - b for c, b in zip(challenger.daily_returns, champion.daily_returns, strict=True)]


def excess_pct(diffs: list[float]) -> float:
    return 100 * SESSIONS_PER_YEAR * fmean(diffs)


def trial_p_value(challenger_base: ArmResult, champion_base: ArmResult, *, seed: int) -> float:
    """One-sided p-value for the base-cost arms, before any multiple-testing adjustment."""
    return p_value(paired_diffs(challenger_base, champion_base), seed=seed)


def compute(
    *,
    data_kind: DataKind,
    champion_base: ArmResult,
    challenger_base: ArmResult,
    champion_stress: ArmResult,
    challenger_stress: ArmResult,
    oos_years: float,
    matured_decisions: int,
    leakage_findings: int,
    risk_violations: int,
    reproduced: bool,
    confidence: float,
    seed: int,
) -> Metrics:
    """`confidence` is this trial's Holm-adjusted one-sided level, not necessarily 0.95: the caller
    works that adjustment out across the whole generation before calling this."""
    diffs = paired_diffs(challenger_base, champion_base)
    stressed = paired_diffs(challenger_stress, champion_stress)
    champion_turnover = turnover(champion_base, oos_years)
    challenger_turnover = turnover(challenger_base, oos_years)
    turnover_ratio = challenger_turnover / champion_turnover if champion_turnover > 0 else float("nan")
    return Metrics(
        data_kind=data_kind,
        leakage_findings=leakage_findings,
        risk_violations=risk_violations,
        reproduced=reproduced,
        oos_years=oos_years,
        matured_decisions=matured_decisions,
        drawdown_worsening_pp=100 * (challenger_base.max_drawdown - champion_base.max_drawdown),
        turnover_ratio=turnover_ratio,
        stressed_excess_return_pct=excess_pct(stressed),
        excess_return_pct=excess_pct(diffs),
        excess_lower_bound_pct=100 * SESSIONS_PER_YEAR * lower_bound(diffs, seed=seed, confidence=confidence),
    )
