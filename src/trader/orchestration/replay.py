"""Deterministic research replay.

Per session: corporate actions, then fills for orders decided earlier, then valuation at the close,
then (on the week's last session) a decision that can only be filled at a later open.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from trader.data.snapshot import canonical, sha256
from trader.data.universe import MarketIndex, decision_sessions
from trader.domain import Action, ActionType, Bar, Dataset
from trader.execution.costs import Friction
from trader.execution.simulator import Intent, Outcome, execute
from trader.features.build import compute
from trader.portfolio.corporate import apply_actions, pay_dividends, restate_price, restate_quantity
from trader.portfolio.ledger import Entry, Ledger
from trader.signals.baseline import Signal, StrategyConfig, decide


@dataclass(frozen=True)
class Valuation:
    session: date
    cash_paise: int
    receivable_paise: int
    market_value_paise: int
    nav_paise: int
    stale: bool
    holdings: dict[str, int]


@dataclass(frozen=True)
class ReplayResult:
    ledger: tuple[Entry, ...]
    valuations: tuple[Valuation, ...]
    signals: tuple[tuple[date, Signal], ...]
    outcomes: tuple[tuple[date, Outcome], ...]
    result_hash: str

    def summary(self) -> dict[str, Any]:
        navs = [v.nav_paise for v in self.valuations]
        peak, drawdown = navs[0], 0.0
        for nav in navs:
            peak = max(peak, nav)
            drawdown = max(drawdown, (peak - nav) / peak)
        decisions = {d for d, _ in self.signals}
        traded = {d for d, s in self.signals if s.action in (Action.BUY, Action.REDUCE, Action.EXIT)}
        return {
            "sessions": len(navs),
            "start_nav_paise": navs[0],
            "end_nav_paise": navs[-1],
            "max_drawdown": drawdown,
            "decisions": len(decisions),
            "no_trade_decisions": len(decisions - traded),
            "fills": sum(e.event_type == "fill" for e in self.ledger),
            "unfilled": sum(o.status == "unfilled" for _, o in self.outcomes),
            "partial": sum(o.status == "partially_filled" for _, o in self.outcomes),
            "charges_paise": -sum(e.cash_delta_paise for e in self.ledger if e.event_type == "fee"),
        }


def run_replay(
    data: Dataset, config: StrategyConfig, starting_cash_paise: int, friction: Friction | None = None
) -> ReplayResult:
    friction = friction or Friction()
    market = MarketIndex(data)
    ledger = Ledger()
    ledger.post(data.sessions[0], "opening", "opening", cash=starting_cash_paise)
    decide_on = decision_sessions(data.sessions)

    pending: list[Intent] = []
    marks: dict[str, int] = {}  # last observed raw close, restated across splits
    valuations: list[Valuation] = []
    signals: list[tuple[date, Signal]] = []
    outcomes: list[tuple[date, Outcome]] = []

    for session in data.sessions:
        today = [a for a in data.actions if a.ex_date == session]
        apply_actions(ledger, session, today, marks)
        for iid in {a.instrument_id for a in today}:
            mine = [a for a in today if a.instrument_id == iid]
            # Orders sized before the ex-date are restated in post-action shares.
            pending = [
                Intent(i.instrument_id, i.side, restate_quantity(i.quantity, mine), i.priority)
                if i.instrument_id == iid
                else i
                for i in pending
                if i.instrument_id != iid or all(a.type is not ActionType.DELISTING for a in mine)
            ]
            if iid in marks:
                marks[iid] = restate_price(marks[iid], mine)  # also keeps a stale mark honest
        pay_dividends(ledger, session)

        if pending:
            bars: dict[str, Bar] = {
                i: b
                for i in {p.instrument_id for p in pending}
                if (b := market.bars.get(i, {}).get(session)) is not None
            }
            volumes = {i: market.reference_volume(i, session) for i in bars}
            fills = execute(ledger, session, pending, bars, friction, volumes=volumes)
            outcomes += [(session, o) for o in fills]
            pending = []  # day orders: anything unfilled lapses

        stale = False
        for iid in ledger.positions():
            bar = market.visible_bar(iid, session, session)
            if bar is None:
                stale = True
            else:
                marks[iid] = bar.close
        value = sum(q * marks[i] for i, q in ledger.positions().items())
        ledger.reconcile()
        valuations.append(
            Valuation(
                session,
                ledger.cash,
                ledger.receivable,
                value,
                ledger.cash + ledger.receivable + value,
                stale,
                ledger.positions(),
            )
        )

        if session not in decide_on:
            continue
        members = market.members(session)
        positions = ledger.positions()
        features = {iid: compute(market, iid, session) for iid in sorted(set(members) | set(positions))}
        nav = valuations[-1].nav_paise  # visible closes only
        for signal in decide(features, members, positions, nav, config):
            signals.append((session, signal))
            delta = signal.target_shares - positions.get(signal.instrument_id, 0)
            if signal.action in (Action.BUY, Action.REDUCE, Action.EXIT) and delta:
                pending.append(
                    Intent(signal.instrument_id, "buy" if delta > 0 else "sell", abs(delta), signal.rank or 0)
                )

    digest = sha256(
        canonical(
            {
                "ledger": [asdict(e) for e in ledger.entries],
                "valuations": [asdict(v) for v in valuations],
                "signals": [[d, asdict(s)] for d, s in signals],
            }
        ).encode()
    )
    return ReplayResult(ledger.entries, tuple(valuations), tuple(signals), tuple(outcomes), digest)
