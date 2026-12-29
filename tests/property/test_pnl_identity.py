"""NAV must equal opening capital plus every source of profit and loss, to the paisa."""

from datetime import UTC, date, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.conftest import flat_dataset
from trader.data.synthetic import generate
from trader.domain import ActionType, CorporateAction
from trader.execution.costs import Friction
from trader.execution.simulator import Intent, execute
from trader.orchestration.replay import run_replay
from trader.portfolio.corporate import apply_actions, pay_dividends
from trader.portfolio.ledger import Ledger
from trader.portfolio.pnl import project
from trader.signals.baseline import StrategyConfig

DATA = flat_dataset({"A": 3_333, "B": 12_345})
DAY = date(2026, 4, 13)
DEEP = {"A": 1_000_000, "B": 1_000_000}


def assert_identity(ledger: Ledger, marks: dict[str, int]) -> None:
    pnl = project(ledger.entries)
    value = sum(q * marks[i] for i, q in ledger.positions().items())
    assert {i: p.shares for i, p in pnl.positions.items()} == ledger.positions()
    assert ledger.cash + ledger.receivable + value == (
        pnl.opening_paise
        + pnl.realised_paise
        + (value - pnl.open_cost_paise)
        + pnl.dividends_paise
        - pnl.fees_paise
    )


order = st.tuples(st.sampled_from("AB"), st.sampled_from(["buy", "sell"]), st.integers(1, 3_000))
kinds = st.sampled_from([ActionType.SPLIT, ActionType.BONUS, ActionType.DIVIDEND, ActionType.DELISTING])


@settings(max_examples=80, deadline=None)
@given(st.lists(order, min_size=1, max_size=6), kinds, st.integers(1, 7), st.integers(1, 7), order)
def test_identity_through_trades_and_corporate_actions(orders, kind, num, den, later):
    ledger = Ledger()
    ledger.post(DATA.sessions[0], "opening", "o", cash=40_000_000)
    bars = {b.instrument_id: b for b in DATA.bars if b.session == DATA.sessions[1]}
    marks = {i: b.close for i, b in bars.items()}
    execute(ledger, DATA.sessions[1], [Intent(*o) for o in orders], bars, Friction(), volumes=DEEP)
    assert_identity(ledger, marks)
    action = CorporateAction(
        action_id="x",
        instrument_id="A",
        type=kind,
        ex_date=DAY,
        available_at=datetime(2026, 4, 1, tzinfo=UTC),
        ratio_num=num,
        ratio_den=den,
        cash_paise=250,
        payment_date=DAY + timedelta(days=3),
    )
    apply_actions(ledger, DAY, [action], marks)
    assert_identity(ledger, marks)
    pay_dividends(ledger, DAY + timedelta(days=4))
    execute(ledger, DATA.sessions[6], [Intent(*later)], bars, Friction(slippage_bps=9), volumes=DEEP)
    assert_identity(ledger, marks)


def test_identity_holds_at_the_end_of_a_full_replay():
    data = generate(7)
    result = run_replay(data, StrategyConfig(), 100_000_000)
    pnl = project(result.ledger)
    last = result.valuations[-1]
    assert last.nav_paise == (
        pnl.opening_paise
        + pnl.realised_paise
        + (last.market_value_paise - pnl.open_cost_paise)
        + pnl.dividends_paise
        - pnl.fees_paise
    )
