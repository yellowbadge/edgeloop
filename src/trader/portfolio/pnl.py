"""Average-cost profit and loss, projected from ledger entries. Exact in integer paise.

Identity (tested): cash + receivable + market value
    = opening + realised + (market value - open cost) + dividends - fees
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from trader.portfolio.ledger import Entry


@dataclass
class Position:
    shares: int = 0
    cost_paise: int = 0  # purchase notional still held; fees are tracked separately


@dataclass
class Pnl:
    opening_paise: int = 0
    realised_paise: int = 0
    dividends_paise: int = 0
    fees_paise: int = 0
    positions: dict[str, Position] = field(default_factory=dict)

    @property
    def open_cost_paise(self) -> int:
        return sum(p.cost_paise for p in self.positions.values())


def project(entries: Iterable[Entry]) -> Pnl:
    out = Pnl()
    for e in entries:
        position = out.positions.setdefault(e.instrument_id, Position()) if e.instrument_id else None
        if e.event_type == "opening":
            out.opening_paise += e.cash_delta_paise
        elif e.event_type == "fee":
            out.fees_paise -= e.cash_delta_paise
        elif e.event_type == "dividend_entitlement":
            out.dividends_paise += e.receivable_delta_paise
        elif e.event_type == "dividend_payment":
            continue
        elif position is not None:
            if e.shares_delta > 0 and e.event_type == "fill":
                position.cost_paise -= e.cash_delta_paise
                position.shares += e.shares_delta
                continue
            if e.event_type in ("fill", "delisting"):
                sold = -e.shares_delta
                released = position.cost_paise * sold // position.shares
                out.realised_paise += e.cash_delta_paise - released
                position.cost_paise -= released
                position.shares += e.shares_delta
            else:  # split or bonus: cash in lieu is a sale of the fraction, releasing its share of cost
                num, den = map(int, e.detail["ratio"].split("/"))
                exact = position.shares * num  # new shares, in units of 1/den
                position.shares += e.shares_delta
                released = position.cost_paise * (exact - position.shares * den) // exact
                out.realised_paise += e.cash_delta_paise - released
                position.cost_paise -= released
    out.positions = {k: v for k, v in out.positions.items() if v.shares}
    return out
