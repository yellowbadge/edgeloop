"""One paper session: corporate actions, fills, valuation, loss limits, then new risk-checked orders.

The engine reads only what was visible at this session's cutoff. It never fills from a bar that arrived
late, so a paper run is never backfilled.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from trader.data.snapshot import canonical, sha256
from trader.data.universe import MarketIndex, decision_sessions
from trader.domain import Action, ActionType, Bar
from trader.execution.costs import Friction, fill_price
from trader.execution.simulator import Intent, execute
from trader.features.build import Features, compute
from trader.paper.model import (
    OPEN,
    Decision,
    Order,
    OrderEvent,
    Outcome,
    RiskEvent,
    State,
    Status,
    Step,
    Valuation,
)
from trader.portfolio.corporate import apply_actions, pay_dividends, restate_price, restate_quantity
from trader.risk.gate import Book, OpenOrder, Request, check
from trader.risk.policy import RiskPolicy
from trader.risk.state import RiskState, escalate, needs_confirmation
from trader.signals.baseline import Signal, decide
from trader.validation.protocol import LABEL_END_SESSIONS


def key(*parts: object) -> str:
    return sha256("|".join(map(str, parts)).encode())[:24]


@dataclass
class Engine:
    run_id: str
    market: MarketIndex
    policy: RiskPolicy
    friction: Friction
    snapshot_id: str

    def __post_init__(self) -> None:
        data = self.market.data
        self.index = self.market.position
        self.decide_on = decision_sessions(data.sessions)
        self.sectors = {i.id: i.sector for i in data.instruments}

    def step(self, state: State, session: date) -> Step:
        out = Step(session)
        self._corporate_actions(state, session, out)
        self._settle(state, session, out)
        value = self._value(state, session, out)
        self._loss_limits(state, value, out)
        self._concentration_breaches(state, value, out)
        if session in self.decide_on:
            self._decide(state, value, out)
        self._mature(state, session, out)
        out.valuation = value
        return out

    # helpers ----------------------------------------------------------------
    def _emit(self, state: State, out: Step, event: OrderEvent) -> None:
        out.order_events.append(event)
        order = event.apply(state.orders[event.order_id])
        if order.status in OPEN:
            state.orders[order.order_id] = order
        else:
            del state.orders[order.order_id]

    def _close(self, state: State, out: Step, order: Order, status: Status, reason: str) -> None:
        self._emit(
            state, out, OrderEvent(order.order_id, out.session, status, order.remaining, reason=reason)
        )

    def _bar(self, instrument_id: str, session: date) -> Bar | None:
        return self.market.visible_bar(instrument_id, session, session)

    def _book(self, state: State, session: date, nav: int, stale: bool, marks: dict[str, int],
              pending: bool) -> Book:  # fmt: skip
        orders = tuple(
            OpenOrder(o.instrument_id, o.side, o.remaining, o.price_paise) for o in state.orders.values()
        )
        prices = dict(marks) | {o.instrument_id: o.price_paise for o in state.orders.values()}
        prices.update({i: p for i, p in marks.items() if i in state.ledger.positions()})
        return Book(session, state.risk, state.ledger.cash, nav, state.ledger.positions(), prices,
                    self.sectors, stale, orders if pending else ())  # fmt: skip

    # 1 ----------------------------------------------------------------------
    def _corporate_actions(self, state: State, session: date, out: Step) -> None:
        today = [a for a in self.market.data.actions if a.ex_date == session]
        marks = dict(state.previous.marks) if state.previous else {}
        apply_actions(state.ledger, session, today, marks)
        for iid in sorted({a.instrument_id for a in today}):
            mine = [a for a in today if a.instrument_id == iid]
            delisted = any(a.type is ActionType.DELISTING for a in mine)
            rescaled = any(a.type in (ActionType.SPLIT, ActionType.BONUS) for a in mine)
            for order in [o for o in state.orders.values() if o.instrument_id == iid]:
                if delisted:
                    self._close(state, out, order, Status.CANCELLED, "DELISTED")
                elif rescaled:
                    remaining = restate_quantity(order.remaining, mine)
                    price = restate_price(order.price_paise, mine)
                    state.orders[order.order_id] = replace(order, price_paise=price)
                    status = order.status if remaining else Status.CANCELLED
                    event = OrderEvent(
                        order.order_id, session, status, remaining, price_paise=price, reason="SPLIT_RESTATED"
                    )
                    self._emit(state, out, event)
            if iid in marks:
                marks[iid] = restate_price(marks[iid], mine)
        if state.previous:
            state.previous = replace(state.previous, marks=marks)
        pay_dividends(state.ledger, session)

    # 2 ----------------------------------------------------------------------
    def _settle(self, state: State, session: date, out: Step) -> None:
        """EL-037: every fill this session sees the previous session's own marks for every
        instrument it has not itself just traded, *plus* the execution-time mark of every
        instrument already filled earlier in this very `_settle` call -- never a later,
        not-yet-settled sibling's price (no lookahead), and never a fixed snapshot for the whole
        session (that was the original bug: a same-session sibling bought or sold earlier today
        stayed priced at yesterday's close for every later check, so its true contribution to
        sector/gross room was stale, letting a later buy in the same bucket be approved past the
        combined cap). `marks` starts as a copy of the previous session's own marks and is
        updated, in place, with each fill's own real price immediately after it settles -- so a
        later fill in this same session's `_fill` calls see every earlier one's true price, and
        only those."""
        previous = state.previous
        due = [o for o in state.orders.values() if o.created_session < session]
        marks = dict(previous.marks) if previous else {}
        for order in sorted(due, key=lambda o: (o.side != "sell", o.priority, o.instrument_id)):
            if order.status is not Status.SUBMITTED:
                self._fill(state, session, order, out, previous, marks)
            current = state.orders.get(order.order_id)
            if current and session >= current.expires_session:
                self._close(state, out, current, Status.EXPIRED, "TIME_IN_FORCE")

    def _fill(self, state: State, session: date, order: Order, out: Step, previous: Valuation | None,
              marks: dict[str, int]) -> None:  # fmt: skip
        iid = order.instrument_id
        if order.side == "buy" and state.risk is not RiskState.RUNNING:
            return self._close(state, out, order, Status.CANCELLED, f"STATE_{state.risk}")
        bar = self._bar(iid, session)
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
            return self._emit(state, out, OrderEvent(order.order_id, session, order.status, order.remaining,
                                                     reason=blocked))  # fmt: skip
        quantity = order.remaining
        if order.side == "buy":
            if bar.open > order.price_paise * (1 + self.policy.max_open_gap_pct / 100):
                return self._close(state, out, order, Status.CANCELLED, "GAP_LIMIT")
            assert previous is not None  # an order always follows a valued session
            price = fill_price(bar.open, "buy", self.friction)
            held = state.ledger.shares(iid)
            # `marks` already carries every earlier-settled fill's own price this session, on top
            # of the previous session's own close for everything else -- see `_settle`'s docstring.
            book_marks = marks | {iid: price}
            nav = previous.nav_paise + held * (price - marks.get(iid, price))
            book = self._book(state, session, nav, previous.stale, book_marks, False)
            request = Request(iid, "buy", quantity, price, order.adv_paise)
            verdict = check(request, book, self.policy, self.friction)
            if not verdict.approved:
                return self._close(state, out, order, Status.CANCELLED, "RECHECK:" + ",".join(verdict.codes))
            quantity = verdict.approved
        before = len(state.ledger.entries)
        [result] = execute(
            state.ledger,
            session,
            [Intent(iid, order.side, quantity)],
            {iid: bar},
            self.friction,
            volumes={iid: self.market.reference_volume(iid, session)},
            max_participation=Decimal(str(self.policy.max_participation_pct)) / 100,
        )
        if not result.filled:
            return self._emit(state, out, OrderEvent(order.order_id, session, order.status, order.remaining,
                                                     reason=result.reason))  # fmt: skip
        remaining = order.remaining - result.filled
        price = state.ledger.entries[before].detail["price_paise"]
        marks[iid] = price  # this fill's own real price, visible to every later fill this session
        status = Status.PARTIALLY_FILLED if remaining else Status.FILLED
        reason = result.reason or ("RISK_RECHECK_CLIP" if quantity < order.remaining else "")
        self._emit(state, out, OrderEvent(order.order_id, session, status, remaining, result.filled, price,
                                          reason))  # fmt: skip

    # 3 ----------------------------------------------------------------------
    def _value(self, state: State, session: date, out: Step) -> Valuation:
        previous = state.previous
        marks = dict(previous.marks) if previous else {}
        stale = False
        for iid in self.sectors:
            bar = self._bar(iid, session)
            if bar is not None:
                marks[iid] = bar.close
            elif state.ledger.shares(iid):
                stale = True
        holdings = state.ledger.positions()
        market_value = sum(q * marks[i] for i, q in holdings.items())
        state.ledger.reconcile()
        nav = state.ledger.cash + state.ledger.receivable + market_value
        opening = state.ledger.entries[0].cash_delta_paise
        peak = max(previous.peak_paise if previous else opening, nav)
        if previous and state.rebaseline_pending:
            peak = max(previous.nav_paise, nav)
        return Valuation(session, state.ledger.cash, state.ledger.receivable, market_value, nav, peak,
                         (peak - nav) / peak if peak else 0.0,
                         nav / previous.nav_paise - 1 if previous else None,
                         stale, holdings, marks, state.risk_seq)  # fmt: skip

    # 4 ----------------------------------------------------------------------
    def _breach(self, state: State, out: Step, target: RiskState, code: str, reason: str) -> None:
        new = escalate(state.risk, target)
        out.risk_events.append(RiskEvent(state.risk, new, code, "system:engine", reason, out.session))
        tightened = new is not state.risk
        state.risk = new
        if tightened and needs_confirmation(new):
            for order in [o for o in state.orders.values() if o.side == "sell"]:
                if order.status is not Status.SUBMITTED:
                    self._close(state, out, order, Status.SUBMITTED, "AWAITING_CONFIRMATION")

    def _loss_limits(self, state: State, value: Valuation, out: Step) -> None:
        limit = self.policy.max_drawdown_pct / 100
        before = 0.0 if not state.previous or state.rebaseline_pending else state.previous.drawdown
        if value.drawdown >= limit and (before < limit or state.risk is RiskState.RUNNING):
            self._breach(state, out, RiskState.HALTED, "DRAWDOWN", f"drawdown {value.drawdown:.2%}")
        if value.daily_return is not None and value.daily_return <= -self.policy.max_daily_loss_pct / 100:
            self._breach(state, out, RiskState.RISK_REVIEW, "DAILY_LOSS", f"day {value.daily_return:.2%}")
        if self.policy.review_on_halted_holding:
            i = self.index[value.session]
            for iid in value.holdings:
                bar = self._bar(iid, value.session)
                earlier = self._bar(iid, self.market.data.sessions[i - 1]) if i else None
                if bar and bar.halted and not (earlier and earlier.halted):
                    self._breach(state, out, RiskState.RISK_REVIEW, "HOLDING_HALTED", iid)
        if state.risk is not RiskState.RUNNING:
            for order in [o for o in state.orders.values() if o.side == "buy"]:
                self._close(state, out, order, Status.CANCELLED, f"STATE_{state.risk}")

    def _concentration_breaches(self, state: State, value: Valuation, out: Step) -> None:
        """EL-025: a cap breached by price drift alone, with no order involved, is otherwise
        invisible. `check()` in risk/gate.py already refuses any further buy into an already-breached
        position, sector, gross or cash-floor bucket (room clips to zero there), but nothing records
        that the breach exists until someone tries to buy into it. This logs it every session it
        persists, the same way `_loss_limits` above logs a persisting drawdown — and, unlike that
        method, it never touches `state.risk`: account-wide loss and drawdown halts stay independent
        of a single name's or sector's drift. A controlled reduction is never affected either: a sell
        never consults these caps at all (risk/gate.py), drift-breach or not."""
        nav = value.nav_paise
        if nav <= 0:
            return
        by_sector: dict[str, int] = {}
        for iid, shares in value.holdings.items():
            mark = value.marks.get(iid)
            if mark is None or not shares:
                continue
            position_value = shares * mark
            weight = position_value / nav
            if weight > self.policy.max_position_pct / 100:
                self._breach(state, out, state.risk, "POSITION_DRIFT", f"{iid} {weight:.2%}")
            sector = self.sectors.get(iid, "UNKNOWN")
            by_sector[sector] = by_sector.get(sector, 0) + position_value
        for sector, total in by_sector.items():
            weight = total / nav
            if weight > self.policy.max_sector_pct / 100:
                self._breach(state, out, state.risk, "SECTOR_DRIFT", f"{sector} {weight:.2%}")
        gross = value.market_value_paise / nav
        if gross > self.policy.max_gross_pct / 100:
            self._breach(state, out, state.risk, "GROSS_DRIFT", f"gross {gross:.2%}")
        cash_pct = value.cash_paise / nav
        if cash_pct < self.policy.min_cash_pct / 100:
            self._breach(state, out, state.risk, "CASH_FLOOR_DRIFT", f"cash {cash_pct:.2%}")

    # 5 ----------------------------------------------------------------------
    def _decide(self, state: State, value: Valuation, out: Step) -> None:
        session = value.session
        for order in list(state.orders.values()):
            self._close(state, out, order, Status.CANCELLED, "SUPERSEDED")
        members = self.market.members(session)
        positions = state.ledger.positions()
        features = {i: compute(self.market, i, session) for i in sorted(set(members) | set(positions))}
        signals = decide(features, members, positions, value.nav_paise, state.strategy)
        order_of = {Action.EXIT: 0, Action.REDUCE: 0, Action.BUY: 1, Action.HOLD: 2, Action.BLOCKED: 2}
        for signal in sorted(signals, key=lambda s: (order_of[s.action], s.rank or 10_000, s.instrument_id)):
            self._propose(state, value, signal, features.get(signal.instrument_id), out)

    def _propose(self, state: State, value: Valuation, signal: Signal, item: Features | None,
                 out: Step) -> None:  # fmt: skip
        session, iid = value.session, signal.instrument_id
        held = state.ledger.shares(iid)
        decision_id = key(self.run_id, session, iid)
        delta = signal.target_shares - held
        trading = signal.action in (Action.BUY, Action.REDUCE, Action.EXIT) and delta != 0
        requested, approved, outcome = 0, 0, "not_applicable"
        codes: tuple[str, ...] = ()
        if trading:
            side = "buy" if delta > 0 else "sell"
            requested = abs(delta)
            price = item.last_close_paise if item else value.marks.get(iid)
            adv = item.adv20_paise if item else None
            book = self._book(state, session, value.nav_paise, value.stale, value.marks, True)
            request = Request(iid, side, requested, price, adv, item is not None)
            verdict = check(request, book, self.policy, self.friction)
            approved, outcome, codes = verdict.approved, verdict.outcome, verdict.codes
            i = self.index[session]
            last = self.market.data.sessions[
                min(i + self.policy.order_valid_sessions, len(self.market.data.sessions) - 1)
            ]
            quantity = approved or requested
            order = Order(key(self.run_id, session, iid, side), decision_id, iid, side, quantity, price or 0,
                          adv or 0, signal.rank or 0, session, last, Status.SUBMITTED, quantity)  # fmt: skip
            out.new_orders.append(order)
            state.orders[order.order_id] = order
            self._emit(state, out, OrderEvent(order.order_id, session, Status.SUBMITTED, quantity))
            if not approved:
                self._close(state, out, state.orders[order.order_id], Status.REJECTED, ",".join(codes))
            elif side == "buy" or not needs_confirmation(state.risk):
                self._emit(state, out, OrderEvent(order.order_id, session, Status.ACCEPTED, quantity,
                                                  reason=",".join(codes), actor="system:risk"))  # fmt: skip
        bar = self._bar(iid, session)
        nav = value.nav_paise
        detail = dict(signal.detail) | {
            "confidence": None,  # a rank rule has no calibrated probability
            "data_available_at": bar.available_at.isoformat() if bar else None,
            "dataset_snapshot_id": self.snapshot_id,
            "strategy_id": state.strategy.id,
            "strategy_hash": sha256(canonical(state.strategy.model_dump()).encode()),
            "position_weight": held * value.marks.get(iid, 0) / nav if nav else None,
            "gross_exposure": value.market_value_paise / nav if nav else None,
            "risk_state": state.risk,
        }
        out.decisions.append(
            Decision(
                decision_id,
                iid,
                session,
                signal.action,
                signal.reason_code,
                signal.rank,
                held,
                signal.target_shares,
                requested,
                approved,
                outcome,
                tuple(codes),
                detail,
            )  # fmt: skip
        )
        state.awaiting_outcome.append((decision_id, iid, session))

    # 6 ----------------------------------------------------------------------
    def _mature(self, state: State, session: date, out: Step) -> None:
        """Record the 5-session label once both opens are visible. Missing stays missing."""
        sessions, now = self.market.data.sessions, self.index[session]
        for decision_id, iid, decided in list(state.awaiting_outcome):
            start = self.index[decided] + 1
            end = self.index[decided] + LABEL_END_SESSIONS
            if end > now:
                continue
            first = self.market.visible_bar(iid, sessions[start], session)
            last = self.market.visible_bar(iid, sessions[end], session)
            if not first or not last or first.open is None or last.open is None:
                continue
            shares, cash = 1.0, 0.0
            for a in self.market.actions.get(iid, []):
                if sessions[start] < a.ex_date <= sessions[end]:
                    if a.type is ActionType.DIVIDEND:
                        cash += shares * a.cash_paise
                    elif a.type is not ActionType.DELISTING:
                        shares *= a.ratio_num / a.ratio_den
            result = (last.open * shares + cash) / first.open - 1
            out.outcomes.append(Outcome(decision_id, session, last.available_at.isoformat(), result))
            state.awaiting_outcome.remove((decision_id, iid, decided))
