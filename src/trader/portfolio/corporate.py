"""Apply corporate actions to holdings at the start of the ex-date, before any fill.

Assumptions (docs/ALGORITHMS.md): entitlement is the holding at the previous close; on a shared
ex-date the dividend is paid on pre-split shares; fractional shares are cashed at the adjusted
previous close; dividend tax and withholding are not modelled.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from fractions import Fraction

from trader.domain import ActionType, CorporateAction
from trader.portfolio.ledger import Ledger

_ORDER = {ActionType.DIVIDEND: 0, ActionType.BONUS: 1, ActionType.SPLIT: 2, ActionType.DELISTING: 3}


def _half_up(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def in_order(actions: Sequence[CorporateAction]) -> list[CorporateAction]:
    """The one order in which same-day actions apply: dividend, bonus, split, delisting."""
    return sorted(actions, key=lambda a: (_ORDER[a.type], a.action_id))


def restate_quantity(quantity: int, actions: Sequence[CorporateAction]) -> int:
    """Restate an unfilled quantity the same way the ledger restates a holding."""
    for action in in_order(actions):
        if action.type in (ActionType.SPLIT, ActionType.BONUS):
            quantity = quantity * action.ratio_num // action.ratio_den
    return quantity


def restate_price(price: int, actions: Sequence[CorporateAction]) -> int:
    """Theoretical ex-price of a pre-action close: less the dividend, then by each ratio."""
    exact = Fraction(price)
    for action in in_order(actions):
        if action.type is ActionType.DIVIDEND:
            exact -= action.cash_paise
        elif action.type is not ActionType.DELISTING:
            exact = exact * action.ratio_den / action.ratio_num
    return _half_up(exact)


def apply_actions(
    ledger: Ledger, session: date, actions: Sequence[CorporateAction], previous_close: dict[str, int]
) -> None:
    ex_prices: dict[str, Fraction] = {}  # previous close restated by each earlier action today
    for action in in_order(actions):
        iid = action.instrument_id
        held = ledger.shares(iid)
        if held == 0:
            continue
        key = f"action:{action.action_id}"
        price = ex_prices.get(iid, Fraction(previous_close.get(iid, 0)))
        if action.type is ActionType.DIVIDEND:
            ex_prices[iid] = price - action.cash_paise
            amount = held * action.cash_paise
            ledger.post(
                session,
                "dividend_entitlement",
                key,
                instrument_id=iid,
                receivable=amount,
                detail={
                    "shares": held,
                    "per_share_paise": action.cash_paise,
                    "payment_date": str(action.payment_date),
                },
            )
        elif action.type is ActionType.DELISTING:
            ledger.post(
                session,
                "delisting",
                key,
                instrument_id=iid,
                shares=-held,
                cash=held * action.cash_paise,
                detail={"recovery_paise": action.cash_paise},
            )
        else:
            exact = Fraction(held * action.ratio_num, action.ratio_den)
            whole = exact.numerator // exact.denominator
            if iid not in previous_close:
                raise KeyError(iid)
            ex_price = ex_prices[iid] = price * action.ratio_den / action.ratio_num
            in_lieu = _half_up((exact - whole) * ex_price)
            ledger.post(
                session,
                action.type.value,
                key,
                instrument_id=iid,
                shares=whole - held,
                cash=in_lieu,
                detail={"ratio": f"{action.ratio_num}/{action.ratio_den}", "cash_in_lieu_paise": in_lieu},
            )


def pay_dividends(ledger: Ledger, session: date) -> None:
    """Move each due receivable into cash on the first session on or after its payment date."""
    for entry in ledger.entries:
        if entry.event_type == "dividend_entitlement" and entry.detail["payment_date"] <= str(session):
            amount = entry.receivable_delta_paise
            ledger.post(
                session,
                "dividend_payment",
                f"pay:{entry.idempotency_key}",
                instrument_id=entry.instrument_id,
                cash=amount,
                receivable=-amount,
            )
