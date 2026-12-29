"""The defects reproduced in EdgeCore (BUGS.md), written as specifications for EdgeLoop."""

from datetime import UTC, date, datetime

from tests.conftest import flat_dataset
from trader.domain import ActionType, CorporateAction
from trader.execution.costs import Friction, charges
from trader.execution.simulator import Intent, execute
from trader.portfolio.corporate import apply_actions
from trader.portfolio.ledger import Ledger
from trader.validation.bootstrap import lower_bound

FREE = Friction(slippage_bps=0)
DEEP = {"X": 1_000_000, "Y": 1_000_000}
DAY = date(2026, 6, 1)


def test_bug_001_bootstrap_is_reproducible_and_seed_is_mandatory():
    diffs = [((i * 37) % 11 - 5) / 1000 for i in range(120)]
    assert lower_bound(diffs, seed=1, resamples=500) == lower_bound(diffs, seed=1, resamples=500)
    assert "seed" not in (lower_bound.__kwdefaults__ or {})


def test_bug_002_delivery_charges_by_side():
    # Rs 1,00,000. STT 100, exchange 3.07, SEBI 0.10, stamp 15 (buy), GST 18% of 3.17 = 0.57
    buy = charges(DAY, "buy", 10_000_000, FREE)
    sell = charges(DAY, "sell", 10_000_000, FREE)
    assert buy == {
        "brokerage": 0,
        "stt": 10_000,
        "exchange": 307,
        "ipft": 0,
        "sebi": 10,
        "stamp": 1_500,
        "dp": 0,
        "gst": 57,
    }
    assert sum(buy.values()) == 11_874
    assert sum(sell.values()) == 10_374


def test_bug_003_two_for_one_split_preserves_value():
    ledger = Ledger()
    ledger.post(DAY, "opening", "open", cash=1_000_000)
    ledger.post(DAY, "fill", "buy", instrument_id="X", shares=100, cash=-1_000_000)
    split = CorporateAction(
        action_id="s",
        instrument_id="X",
        type=ActionType.SPLIT,
        ex_date=DAY,
        available_at=datetime(2026, 5, 1, tzinfo=UTC),
        ratio_num=2,
    )
    apply_actions(ledger, DAY, [split], {"X": 10_000})
    assert ledger.shares("X") == 200
    assert ledger.shares("X") * 5_000 + ledger.cash == 1_000_000  # Rs 10,000 unchanged
    apply_actions(ledger, DAY, [split], {"X": 10_000})  # retried job
    assert ledger.shares("X") == 200


def test_bug_004_sells_fund_buys_in_a_rotation():
    data = flat_dataset({"X": 10_000, "Y": 10_000})
    day = data.sessions[1]
    bars = {b.instrument_id: b for b in data.bars if b.session == day}
    ledger = Ledger()
    ledger.post(data.sessions[0], "opening", "open", cash=10_000_000)
    execute(
        ledger, data.sessions[0], [Intent("X", "buy", 100), Intent("Y", "buy", 850)], bars, FREE, volumes=DEEP
    )
    assert ledger.positions() == {"X": 100, "Y": 850}
    # Buy listed first on purpose: ordering must not depend on the caller.
    execute(ledger, day, [Intent("X", "buy", 750), Intent("Y", "sell", 750)], bars, FREE, volumes=DEEP)
    assert ledger.positions() == {"X": 850, "Y": 100}
    ledger.reconcile()
