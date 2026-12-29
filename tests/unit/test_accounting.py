from datetime import UTC, date, datetime

import pytest

from tests.conftest import flat_dataset
from trader.domain import ActionType, CorporateAction
from trader.errors import LedgerError
from trader.execution.costs import Friction, charges, fill_price, schedule_for
from trader.execution.simulator import Intent, execute
from trader.portfolio.corporate import apply_actions, pay_dividends
from trader.portfolio.ledger import Ledger

KNOWN = datetime(2026, 4, 1, tzinfo=UTC)


def held(shares: int = 100, cash: int = 0) -> Ledger:
    ledger = Ledger()
    ledger.post(date(2026, 4, 1), "opening", "open", cash=cash + shares * 100)
    ledger.post(date(2026, 4, 1), "fill", "f", instrument_id="X", shares=shares, cash=-shares * 100)
    return ledger


def action(kind: ActionType, **extra) -> CorporateAction:
    return CorporateAction(
        action_id=kind.value,
        instrument_id="X",
        type=kind,
        ex_date=date(2026, 4, 10),
        available_at=KNOWN,
        **extra,
    )


def test_dividend_is_receivable_on_ex_date_and_cash_on_payment_date():
    ledger = held()
    dividend = action(ActionType.DIVIDEND, cash_paise=500, payment_date=date(2026, 4, 24))
    apply_actions(ledger, date(2026, 4, 10), [dividend], {"X": 100})
    assert (ledger.cash, ledger.receivable) == (0, 50_000)
    pay_dividends(ledger, date(2026, 4, 23))
    assert (ledger.cash, ledger.receivable) == (0, 50_000)
    pay_dividends(ledger, date(2026, 4, 27))  # first session after the payment date
    pay_dividends(ledger, date(2026, 4, 28))
    assert (ledger.cash, ledger.receivable) == (50_000, 0)


def test_entitlement_is_the_holding_before_the_ex_date():
    ledger = Ledger()
    ledger.post(date(2026, 4, 1), "opening", "open", cash=1_000)
    apply_actions(
        ledger,
        date(2026, 4, 10),
        [action(ActionType.DIVIDEND, cash_paise=500, payment_date=date(2026, 4, 24))],
        {},
    )
    assert ledger.receivable == 0


def test_fractional_entitlement_is_cashed():
    ledger = held(shares=5)
    apply_actions(ledger, date(2026, 4, 10), [action(ActionType.BONUS, ratio_num=3, ratio_den=2)], {"X": 300})
    assert ledger.shares("X") == 7  # 7.5 shares
    assert ledger.cash == 100  # half a share at the ex price of 200


def test_delisting_removes_the_position_at_recovery_value():
    ledger = held()
    apply_actions(ledger, date(2026, 4, 10), [action(ActionType.DELISTING, cash_paise=40)], {"X": 100})
    assert ledger.positions() == {} and ledger.cash == 4_000


def test_ledger_refuses_negative_balances_and_replays_are_ignored():
    ledger = held()
    with pytest.raises(LedgerError):
        ledger.post(date(2026, 4, 2), "fill", "over", instrument_id="X", shares=-101, cash=1)
    with pytest.raises(LedgerError):
        ledger.post(date(2026, 4, 2), "fee", "poor", cash=-1)
    assert ledger.post(date(2026, 4, 2), "fill", "f", instrument_id="X", shares=1) is False
    assert ledger.shares("X") == 100


def test_partial_fill_reconciles_cash_and_position():
    data = flat_dataset({"X": 10_000})
    day = data.sessions[1]
    bar = next(b for b in data.bars if b.session == day)
    ledger = Ledger()
    ledger.post(data.sessions[0], "opening", "open", cash=10_000_000)
    [outcome] = execute(
        ledger, day, [Intent("X", "buy", 500)], {"X": bar}, Friction(slippage_bps=0), volumes={"X": 1_000}
    )
    assert (outcome.status, outcome.reason, outcome.filled) == ("partially_filled", "PARTICIPATION_CAP", 100)
    fees = sum(charges(day, "buy", 1_000_000, Friction(slippage_bps=0)).values())
    assert ledger.cash == 10_000_000 - 1_000_000 - fees and ledger.shares("X") == 100
    ledger.reconcile()


@pytest.mark.parametrize(
    ("change", "reason"), [({"open": None}, "MISSING_OPEN"), ({"halted": True}, "HALTED")]
)
def test_no_fill_without_a_tradable_open(change, reason):
    data = flat_dataset({"X": 10_000})
    bar = data.bars[1].model_copy(update=change)
    ledger = Ledger()
    ledger.post(data.sessions[0], "opening", "open", cash=10_000_000)
    [outcome] = execute(ledger, bar.session, [Intent("X", "buy", 1)], {"X": bar}, Friction(), volumes={})
    assert (outcome.status, outcome.reason) == ("unfilled", reason)


def test_slippage_moves_the_price_against_the_trader():
    friction = Friction(slippage_bps=10)
    assert fill_price(10_000, "buy", friction) == 10_010
    assert fill_price(10_000, "sell", friction) == 9_990


def test_charge_schedule_is_dated_and_refuses_to_guess():
    assert schedule_for(date(2026, 2, 27)).id == "nse-delivery-2024-10"
    assert schedule_for(date(2026, 3, 2)).id == "nse-delivery-2026-03"
    with pytest.raises(ValueError):
        schedule_for(date(2024, 9, 30))
