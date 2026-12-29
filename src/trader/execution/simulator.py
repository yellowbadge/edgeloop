"""Fill simulation at the session open. Sells run first so their proceeds can fund buys.

This is a research simulator. It applies cash and participation limits only; the independent risk
gate arrives in M2, so these fills are never paper orders.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from trader.domain import Bar
from trader.execution.costs import Friction, charges, fill_price
from trader.portfolio.ledger import Ledger


@dataclass(frozen=True)
class Intent:
    instrument_id: str
    side: str  # buy | sell
    quantity: int
    priority: int = 0  # lower is better; buys only


@dataclass(frozen=True)
class Outcome:
    intent: Intent
    filled: int
    status: str  # filled | partially_filled | unfilled
    reason: str


def execute(
    ledger: Ledger,
    session: date,
    intents: Sequence[Intent],
    bars: dict[str, Bar],
    friction: Friction,
    *,
    volumes: Mapping[str, int],
    max_participation: Decimal = Decimal("0.10"),
) -> list[Outcome]:
    ordered = sorted(
        intents, key=lambda i: (i.side != "sell", i.priority if i.side == "buy" else 0, i.instrument_id)
    )
    outcomes: list[Outcome] = []
    for intent in ordered:
        bar = bars.get(intent.instrument_id)
        blocked = (
            "NO_BAR"
            if bar is None
            else "HALTED"
            if bar.halted
            else "MISSING_OPEN"
            if bar.open is None
            else ""
        )
        if blocked or bar is None or bar.open is None:
            outcomes.append(Outcome(intent, 0, "unfilled", blocked))
            continue
        key = f"fill:{session}:{intent.instrument_id}:{intent.side}"
        if any(e.idempotency_key == key for e in ledger.entries):
            outcomes.append(Outcome(intent, 0, "unfilled", "DUPLICATE_ORDER"))
            continue
        if not bar.volume:
            outcomes.append(Outcome(intent, 0, "unfilled", "NO_VOLUME"))
            continue
        price = fill_price(bar.open, intent.side, friction)
        quantity, reason = intent.quantity, ""
        liquidity = int(volumes.get(intent.instrument_id, 0) * max_participation)
        if quantity > liquidity:
            quantity, reason = liquidity, "PARTICIPATION_CAP"
        if intent.side == "sell":
            if quantity > ledger.shares(intent.instrument_id):
                quantity, reason = ledger.shares(intent.instrument_id), "HOLDING_CAP"
        else:
            affordable = min(quantity, ledger.cash // price)
            while (
                affordable > 0
                and affordable * price + sum(charges(session, "buy", affordable * price, friction).values())
                > ledger.cash
            ):
                affordable -= 1
            if affordable < quantity:
                quantity, reason = affordable, "CASH_CAP"
        if quantity <= 0:
            outcomes.append(Outcome(intent, 0, "unfilled", reason or "ZERO_QUANTITY"))
            continue
        notional = quantity * price
        sold_today = any(
            e.session == session
            and e.event_type == "fill"
            and e.shares_delta < 0
            and e.instrument_id == intent.instrument_id
            for e in ledger.entries
        )
        lines = charges(session, intent.side, notional, friction, first_sell_of_day=not sold_today)
        fee = sum(lines.values())
        sign = 1 if intent.side == "buy" else -1
        if -sign * notional - fee + ledger.cash < 0:  # charges can exceed the value of a tiny sale
            outcomes.append(Outcome(intent, 0, "unfilled", "FEES_EXCEED_CASH"))
            continue
        if ledger.post(
            session,
            "fill",
            key,
            instrument_id=intent.instrument_id,
            shares=sign * quantity,
            cash=-sign * notional,
            detail={"price_paise": price, "reference_paise": bar.open},
        ):
            ledger.post(
                session,
                "fee",
                f"{key}:fee",
                instrument_id=intent.instrument_id,
                cash=-fee,
                detail=dict(lines),
            )
        status = "filled" if quantity == intent.quantity else "partially_filled"
        outcomes.append(Outcome(intent, quantity, status, reason))
    return outcomes
