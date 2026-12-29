"""Records of the paper engine. Orders and risk state are projections of append-only events."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from typing import Any

from trader.portfolio.ledger import Ledger
from trader.risk.state import RiskState
from trader.signals.baseline import StrategyConfig


class Status(StrEnum):
    SUBMITTED = "SUBMITTED"  # proposed; waiting for the gate or a human
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


OPEN = (Status.SUBMITTED, Status.ACCEPTED, Status.PARTIALLY_FILLED)


@dataclass(frozen=True)
class Order:
    order_id: str
    decision_id: str
    instrument_id: str
    side: str
    quantity: int
    price_paise: int  # decision close: the price the order was sized at
    adv_paise: int
    priority: int
    created_session: date
    expires_session: date
    status: Status
    remaining: int


@dataclass(frozen=True)
class OrderEvent:
    order_id: str
    session: date
    status: Status
    remaining: int
    filled: int = 0
    price_paise: int | None = None
    reason: str = ""
    actor: str = "system:engine"

    def apply(self, order: Order) -> Order:
        return replace(order, status=self.status, remaining=self.remaining)


@dataclass(frozen=True)
class RiskEvent:
    from_state: RiskState
    to_state: RiskState
    code: str
    actor: str
    reason: str
    session: date | None = None
    rebaseline: bool = False  # the drawdown peak restarts from current NAV


@dataclass(frozen=True)
class Decision:
    decision_id: str
    instrument_id: str
    session: date
    action: str
    reason_code: str
    rank: int | None
    current_shares: int
    target_shares: int
    requested: int
    approved: int
    risk_outcome: str  # approved | clipped | rejected | not_applicable
    risk_codes: tuple[str, ...]
    detail: dict[str, Any]


@dataclass(frozen=True)
class Outcome:
    decision_id: str
    recorded_session: date
    available_at: str
    forward_return: float


@dataclass(frozen=True)
class Valuation:
    session: date
    cash_paise: int
    receivable_paise: int
    market_value_paise: int
    nav_paise: int
    peak_paise: int
    drawdown: float
    daily_return: float | None
    stale: bool
    holdings: dict[str, int]
    marks: dict[str, int]
    risk_seq: int  # last risk event seen, so a rebaseline applies exactly once


@dataclass
class State:
    ledger: Ledger
    strategy: StrategyConfig
    risk: RiskState
    risk_seq: int
    orders: dict[str, Order] = field(default_factory=dict)  # open orders only
    previous: Valuation | None = None
    rebaseline_pending: bool = False
    awaiting_outcome: list[tuple[str, str, date]] = field(default_factory=list)  # id, instrument, session


@dataclass
class Step:
    """Everything one session adds. Written atomically or not at all."""

    session: date
    valuation: Valuation | None = None
    new_orders: list[Order] = field(default_factory=list)
    order_events: list[OrderEvent] = field(default_factory=list)
    risk_events: list[RiskEvent] = field(default_factory=list)
    decisions: list[Decision] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
