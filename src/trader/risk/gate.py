"""The independent risk gate. Pure: same inputs, same answer, no database and no strategy access.

A buy is sized against the *projected* book: current holdings, plus open buys, minus open sells, with
cash reduced by open buys including charges. It is checked again against the actual book at the fill price.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from trader.execution.costs import Friction, charges
from trader.risk.policy import RiskPolicy
from trader.risk.state import RiskState


@dataclass(frozen=True)
class OpenOrder:
    instrument_id: str
    side: str  # buy | sell
    quantity: int  # still unfilled
    price_paise: int  # reference price the order was sized at


@dataclass(frozen=True)
class Book:
    session: date
    state: RiskState
    cash_paise: int
    nav_paise: int
    holdings: Mapping[str, int]
    prices: Mapping[str, int]  # mark for every holding and open order
    sectors: Mapping[str, str]
    stale: bool  # some holding has no current price
    open_orders: Sequence[OpenOrder] = ()


@dataclass(frozen=True)
class Request:
    instrument_id: str
    side: str
    quantity: int
    price_paise: int | None
    adv_paise: int | None
    eligible: bool = True


@dataclass(frozen=True)
class Verdict:
    approved: int
    codes: tuple[str, ...]  # why it was rejected or clipped

    @property
    def outcome(self) -> str:
        return "rejected" if not self.approved else "clipped" if self.codes else "approved"


def _reject(code: str) -> Verdict:
    return Verdict(0, (code,))


def check(request: Request, book: Book, policy: RiskPolicy, friction: Friction) -> Verdict:
    iid, wanted = request.instrument_id, request.quantity
    if wanted <= 0 or request.side not in ("buy", "sell"):
        return _reject("INVALID_ORDER")
    if request.side == "sell":
        # Risk-reducing only: never more than is held and not already committed to another sell.
        committed = sum(o.quantity for o in book.open_orders if o.instrument_id == iid and o.side == "sell")
        free = max(book.holdings.get(iid, 0) - committed, 0)
        if not free:
            return _reject("NOTHING_TO_SELL")
        return Verdict(min(wanted, free), ("HOLDING_CAP",) if wanted > free else ())

    if book.state is not RiskState.RUNNING:
        return _reject(f"STATE_{book.state}")
    if book.stale:
        return _reject("STALE_DATA")
    price = request.price_paise
    if price is None or price <= 0:
        return _reject("NO_PRICE")
    if not request.eligible:
        return _reject("NOT_ELIGIBLE")
    if request.adv_paise is None or request.adv_paise <= 0:
        return _reject("NO_LIQUIDITY_DATA")
    if book.nav_paise <= 0:
        return _reject("NO_CAPITAL")

    buffer = 1 + policy.cost_buffer_pct / 100
    nav = book.nav_paise
    value: dict[str, float] = {
        i: q * book.prices[i] for i, q in book.holdings.items()
    }  # projected position values
    cash = float(book.cash_paise)
    ordered_value = 0.0
    for order in book.open_orders:
        amount = order.quantity * order.price_paise
        if order.side == "buy":
            value[order.instrument_id] = value.get(order.instrument_id, 0) + amount
            cash -= amount * buffer
        else:
            value[order.instrument_id] = value.get(order.instrument_id, 0) - amount
        if order.instrument_id == iid:
            ordered_value += amount

    sector = book.sectors.get(iid, "UNKNOWN")
    room = {
        "POSITION_CAP": policy.max_position_pct / 100 * nav - value.get(iid, 0),
        "SECTOR_CAP": policy.max_sector_pct / 100 * nav
        - sum(v for i, v in value.items() if book.sectors.get(i, "UNKNOWN") == sector),
        "GROSS_CAP": policy.max_gross_pct / 100 * nav - sum(value.values()),
        "ADV_CLIP": policy.max_adv_pct / 100 * request.adv_paise - ordered_value,
        "CASH_FLOOR": (cash - policy.min_cash_pct / 100 * nav) / buffer,
    }
    limits = {code: max(int(amount // price), 0) for code, amount in room.items()}
    approved = min(wanted, *limits.values())
    # Charges come out of the same cash and are not covered by the percentage buffer for tiny floors.
    while approved and (
        approved * price * buffer + sum(charges(book.session, "buy", approved * price, friction).values())
        > cash - policy.min_cash_pct / 100 * nav
    ):
        approved -= 1
        limits["CASH_FLOOR"] = approved
    codes = tuple(code for code, limit in limits.items() if limit < wanted and limit == approved)
    return Verdict(approved, codes)
