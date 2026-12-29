from datetime import UTC, date, datetime

from hypothesis import given, settings
from hypothesis import strategies as st

from tests.conftest import flat_dataset
from trader.domain import ActionType, CorporateAction
from trader.execution.costs import Friction
from trader.execution.simulator import Intent, execute
from trader.portfolio.corporate import apply_actions
from trader.portfolio.ledger import Ledger

DATA = flat_dataset({"A": 3_333, "B": 12_345, "C": 99_999})


@given(st.integers(1, 100_000), st.integers(1, 20), st.integers(1, 20), st.integers(1, 1_000_000))
def test_split_conserves_value_to_within_rounding(shares, num, den, price):
    ledger = Ledger()
    ledger.post(date(2026, 4, 1), "opening", "o")
    ledger.post(date(2026, 4, 1), "fill", "f", instrument_id="X", shares=shares)
    split = CorporateAction(
        action_id="s",
        instrument_id="X",
        type=ActionType.SPLIT,
        ex_date=date(2026, 4, 2),
        available_at=datetime(2026, 4, 1, tzinfo=UTC),
        ratio_num=num,
        ratio_den=den,
    )
    apply_actions(ledger, date(2026, 4, 2), [split], {"X": price})
    after = ledger.shares("X") * (price * den / num) + ledger.cash
    assert abs(after - shares * price) <= 0.5 + 1e-6


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.tuples(st.sampled_from("ABC"), st.sampled_from(["buy", "sell"]), st.integers(1, 5_000)), max_size=8
    )
)
def test_cash_and_positions_conserve_under_any_order_flow(orders):
    ledger = Ledger()
    ledger.post(DATA.sessions[0], "opening", "o", cash=50_000_000)
    for index, session in enumerate(DATA.sessions[1:4]):
        bars = {b.instrument_id: b for b in DATA.bars if b.session == session}
        intents = {(i, s): Intent(i, s, q) for i, s, q in orders[index:]}
        execute(
            ledger,
            session,
            list(intents.values()),
            bars,
            Friction(slippage_bps=7),
            volumes=dict.fromkeys("ABC", 1_000_000),
        )
        ledger.reconcile()
        assert ledger.cash >= 0 and all(q > 0 for q in ledger.positions().values())
    traded = -sum(e.cash_delta_paise for e in ledger.entries if e.event_type == "fill")
    fees = -sum(e.cash_delta_paise for e in ledger.entries if e.event_type == "fee")
    assert ledger.cash == 50_000_000 - traded - fees
