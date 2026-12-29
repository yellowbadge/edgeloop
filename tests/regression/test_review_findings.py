"""Defects found by the independent M1 review (BUGS.md EL-009 to EL-015)."""

from datetime import UTC, date, datetime
from itertools import permutations

import pytest

from tests.conftest import flat_dataset
from trader.data.synthetic import generate
from trader.data.universe import MarketIndex
from trader.data.validation import validate
from trader.domain import ActionType, CorporateAction
from trader.execution.costs import Friction
from trader.execution.simulator import Intent, execute
from trader.orchestration.replay import run_replay
from trader.portfolio.corporate import apply_actions, restate_price, restate_quantity
from trader.portfolio.ledger import Ledger
from trader.portfolio.pnl import project
from trader.signals.baseline import StrategyConfig

DAY = date(2026, 4, 10)
KNOWN = datetime(2026, 4, 1, tzinfo=UTC)
PRICE = 36_000  # divisible by every ratio below, so expected values are exact


def action(name: str, kind: ActionType, **extra) -> CorporateAction:
    return CorporateAction(
        action_id=name, instrument_id="X", type=kind, ex_date=DAY, available_at=KNOWN, **extra
    )


DIVIDEND = action("d", ActionType.DIVIDEND, cash_paise=900, payment_date=date(2026, 4, 20))
BONUS = action("b", ActionType.BONUS, ratio_num=3, ratio_den=2)
CONSOLIDATION = action("c", ActionType.SPLIT, ratio_num=1, ratio_den=2)


@pytest.mark.parametrize("combo", [(DIVIDEND, CONSOLIDATION), (BONUS, CONSOLIDATION), (DIVIDEND, BONUS)])
@pytest.mark.parametrize("shares", [1, 2, 3, 7])
def test_same_day_actions_conserve_value_in_any_input_order(combo, shares):
    for listed in permutations(combo):
        ledger = Ledger()
        ledger.post(DAY, "opening", "o", cash=shares * PRICE)
        ledger.post(DAY, "fill", "f", instrument_id="X", shares=shares, cash=-shares * PRICE)
        apply_actions(ledger, DAY, listed, {"X": PRICE})
        ex_price = restate_price(PRICE, listed)
        value = ledger.cash + ledger.receivable + ledger.shares("X") * ex_price
        assert abs(value - shares * PRICE) <= 1
        assert restate_quantity(shares, listed) == ledger.shares("X")


def test_cash_in_lieu_releases_its_share_of_cost():
    ledger = Ledger()
    ledger.post(DAY, "opening", "o", cash=300)
    ledger.post(DAY, "fill", "f", instrument_id="X", shares=3, cash=-300)
    apply_actions(ledger, DAY, [CONSOLIDATION], {"X": 100})
    pnl = project(ledger.entries)
    assert (pnl.realised_paise, pnl.open_cost_paise) == (0, 200)


def test_fill_size_ignores_the_execution_days_volume():
    data = flat_dataset({"X": 10_000})
    day = data.sessions[3]
    sizes = []
    for volume in (1_000, 1_000_000_000):
        bars = tuple(b.model_copy(update={"volume": volume}) if b.session == day else b for b in data.bars)
        market = MarketIndex(data.model_copy(update={"bars": bars}))
        ledger = Ledger()
        ledger.post(data.sessions[0], "opening", "o", cash=10**12)
        [result] = execute(
            ledger,
            day,
            [Intent("X", "buy", 500_000)],
            {"X": market.bars["X"][day]},
            Friction(),
            volumes={"X": market.reference_volume("X", day)},
        )
        sizes.append(result.filled)
    assert sizes == [100_000, 100_000]  # 10% of the trailing median of 1,000,000


def test_a_repeated_intent_is_not_reported_as_filled():
    data = flat_dataset({"X": 10_000})
    bar = data.bars[1]
    ledger = Ledger()
    ledger.post(data.sessions[0], "opening", "o", cash=10_000_000)
    first, second = execute(
        ledger,
        bar.session,
        [Intent("X", "buy", 10), Intent("X", "buy", 5)],
        {"X": bar},
        Friction(),
        volumes={"X": 1_000_000},
    )
    assert first.filled == 10 and (second.filled, second.reason) == (0, "DUPLICATE_ORDER")


def test_nothing_trades_after_a_delisting():
    data = flat_dataset({"X": 10_000})
    gone = data.sessions[2]
    delisting = CorporateAction(
        action_id="x",
        instrument_id="X",
        type=ActionType.DELISTING,
        ex_date=gone,
        available_at=KNOWN,
        cash_paise=1,
    )
    bad = data.model_copy(update={"actions": (delisting,)})
    assert "BAR_AFTER_DELISTING" in {i.code for i in validate(bad)}
    assert MarketIndex(bad).members(gone) == []
    assert MarketIndex(bad).members(data.sessions[1]) == ["X"]


def test_truncating_the_future_leaves_the_past_identical():
    full = generate(7)
    cut = full.sessions[430]
    short = full.model_copy(
        update={
            "sessions": tuple(s for s in full.sessions if s <= cut),
            "bars": tuple(b for b in full.bars if b.session <= cut),
        }
    )
    a = run_replay(full, StrategyConfig(), 100_000_000)
    b = run_replay(short, StrategyConfig(), 100_000_000)
    assert [e for e in a.ledger if e.session <= cut] == [e for e in b.ledger if e.session <= cut]
    assert [s for s in a.signals if s[0] < cut] == [s for s in b.signals if s[0] < cut]
