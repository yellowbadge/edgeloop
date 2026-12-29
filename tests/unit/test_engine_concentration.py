"""EL-025: a position, sector, gross or cash-floor cap breached by price drift alone must be
journalled, with the account-wide risk state left untouched either way."""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest

from trader.data.universe import MarketIndex
from trader.domain import DataKind, Dataset, Instrument
from trader.execution.costs import Friction
from trader.paper.engine import Engine
from trader.paper.model import State, Step, Valuation
from trader.portfolio.ledger import Ledger
from trader.risk.policy import RiskPolicy
from trader.risk.state import RiskState
from trader.signals.baseline import StrategyConfig

SESSION = date(2026, 6, 1)
AT = datetime.combine(SESSION, time(10, 30, tzinfo=UTC))
POLICY = RiskPolicy(
    id="test",
    synthetic_only=True,
    max_position_pct=10,
    max_sector_pct=25,
    max_gross_pct=90,
    min_cash_pct=10,
    max_adv_pct=2,
    max_participation_pct=10,
    cost_buffer_pct=1,
    max_open_gap_pct=8,
    max_daily_loss_pct=2,
    max_drawdown_pct=10,
    order_valid_sessions=3,
)


def engine() -> Engine:
    instruments = (
        Instrument(id="A", symbol="A", sector="ALPHA", active_from=SESSION),
        Instrument(id="B", symbol="B", sector="ALPHA", active_from=SESSION),
        Instrument(id="D", symbol="D", sector="ALPHA", active_from=SESSION),
        Instrument(id="C", symbol="C", sector="BETA", active_from=SESSION),
    )
    data = Dataset(
        kind=DataKind.SYNTHETIC,
        provider_id="synthetic",
        sessions=(SESSION,),
        instruments=instruments,
        bars=(),
        actions=(),
        membership=(),
    )
    return Engine("run", MarketIndex(data), POLICY, Friction(), "snapshot")


def state(risk: RiskState = RiskState.RUNNING) -> State:
    return State(Ledger(), StrategyConfig(), risk, 0)


def value(nav: int, cash: int, holdings: dict[str, int], marks: dict[str, int]) -> Valuation:
    market_value = sum(q * marks[i] for i, q in holdings.items())
    return Valuation(SESSION, cash, 0, market_value, nav, nav, 0.0, None, False, holdings, marks, 0)


def codes(out: Step) -> list[str]:
    return [e.code for e in out.risk_events]


def test_a_single_name_over_the_cap_from_price_drift_is_journalled():
    eng, st, out = engine(), state(), Step(SESSION)
    # Bought at exactly 10%; nothing changed except A's price doubling.
    nav = 1_000_000_00
    v = value(nav, cash=900_000_00, holdings={"A": 1000}, marks={"A": 200_00})  # 20% of NAV now
    eng._concentration_breaches(st, v, out)
    assert "POSITION_DRIFT" in codes(out)
    assert st.risk is RiskState.RUNNING  # EL-025: never escalates account-wide state


def test_three_names_sharing_a_sector_breach_the_sector_cap_without_any_one_breaching_its_own():
    eng, st, out = engine(), state(), Step(SESSION)
    nav = 1_000_000_00
    # 9% each in A, B, D (all ALPHA) = 27%, over the 25% sector cap, with none over the 10% position cap.
    v = value(
        nav,
        cash=730_000_00,
        holdings={"A": 900, "B": 900, "D": 900},
        marks={"A": 100_00, "B": 100_00, "D": 100_00},
    )
    eng._concentration_breaches(st, v, out)
    assert "SECTOR_DRIFT" in codes(out) and "POSITION_DRIFT" not in codes(out)
    assert st.risk is RiskState.RUNNING


def test_gross_exposure_and_cash_floor_drift_together_from_broad_appreciation():
    eng, st, out = engine(), state(), Step(SESSION)
    # A single holding at 91% of NAV: under the 10% position cap is impossible here, so instead
    # this uses one large position purely to drive gross and cash past their own caps; position/sector
    # codes may also fire, which is fine -- this test only asserts GROSS_DRIFT and CASH_FLOOR_DRIFT appear.
    v = value(1_000_000_00, cash=9_000_00, holdings={"A": 1}, marks={"A": 91_000_000})
    eng._concentration_breaches(st, v, out)
    assert "GROSS_DRIFT" in codes(out)
    assert "CASH_FLOOR_DRIFT" in codes(out)
    assert st.risk is RiskState.RUNNING


def test_nothing_journalled_when_everything_is_within_limits():
    eng, st, out = engine(), state(), Step(SESSION)
    v = value(1_000_000_00, cash=500_000_00, holdings={"A": 500}, marks={"A": 100_00})
    eng._concentration_breaches(st, v, out)
    assert codes(out) == []


def test_a_breach_already_at_halted_stays_halted_not_escalated_or_relaxed():
    eng, out = engine(), Step(SESSION)
    st = state(RiskState.HALTED)
    v = value(1_000_000_00, cash=900_000_00, holdings={"A": 1000}, marks={"A": 200_00})
    eng._concentration_breaches(st, v, out)
    assert "POSITION_DRIFT" in codes(out)
    assert st.risk is RiskState.HALTED
    [event] = [e for e in out.risk_events if e.code == "POSITION_DRIFT"]
    assert event.from_state is RiskState.HALTED and event.to_state is RiskState.HALTED


@pytest.mark.parametrize("nav", [0, -1])
def test_a_non_positive_nav_is_skipped_rather_than_dividing_by_it(nav):
    eng, st, out = engine(), state(), Step(SESSION)
    v = value(nav, cash=0, holdings={}, marks={})
    eng._concentration_breaches(st, v, out)
    assert codes(out) == []
