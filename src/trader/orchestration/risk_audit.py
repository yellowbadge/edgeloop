"""M5 Section 1 hardening (EL-034, then an independent review of 519fc03/0a1a3ca): `risk_events`
conflates four structurally different things into one "risk_violations" integrity count -- a
candidate's own passive price drift (no order involved), the engine correctly opening a review or
halt (the policy working as designed), and an actual unauthorized risk-increasing execution (a real
gate bypass) all counted the same way, so the champion's own ordinary drift alone was enough to
reject every real trial before guardrails or improvement were ever reached.

This module classifies every risk event into the class it actually is, and separately audits for
the one class that must never be hidden by being folded into a count that also contains harmless
drift: a fill that actually caused a cap or floor to be crossed, or a buy that filled while the
account was not RUNNING.

Exact, not heuristic: a prior version of this audit compared one session's end-of-day weight
against the *previous* session's end-of-day weight, with a 1.5x tolerance over the cap to separate
"this is probably just price drift" from "this is probably a fill". That mixed two different
sources of change (price movement between sessions, and the session's own fills) into one
comparison, so it needed a fudge factor to avoid flagging ordinary drift.

A second pass holding marks and NAV fixed at *this session's own end-of-day* values (varying only
the holdings, via `_holdings_before`) turned out to be *too* exact in the wrong direction: it
compared against a NAV/marks basis the risk gate never actually had. At the time, `risk.gate.check`
sized every fill against the *previous* session's own NAV and marks, updating only the *traded*
instrument's own mark to today's fill price -- every untraded instrument, even one in the same
sector or gross exposure bucket, kept *yesterday's* mark for the whole session from the gate's
point of view. A position correctly sized to land at or under the cap on that basis could land a
hair over it once the session's *own* end-of-day valuation marked every other, untraded instrument
to *today's* close too -- ordinary same-session market movement in names the trade never touched,
not a gate bypass. Comparing against the session's own final valuation (as the second pass did)
flagged this ordinary drift as a breach.

This version instead reconstructs the exact basis the gate itself used, per fill, by replaying
each session's own fills in their actual settlement order. `_fills_by_session` preserves
`order_events`' own insertion order, which matches `paper.engine._settle`'s own
(`sorted(due, key=lambda o: (o.side != "sell", ...))`: every sell before every buy, buys then in
priority/instrument-id order) -- so walking the fills forward from `_holdings_before`'s
reconstructed start-of-session state reproduces the exact live `book.holdings` and cash
`risk.gate.check` saw at the moment of *each* buy fill's own check, never a single before/after
snapshot for the whole session. `_gate_nav` computes NAV the same way: the previous session's own
NAV plus only *this one instrument's* own price delta against its own pre-trade holdings, mirroring
`paper.engine.Engine._fill`'s own `nav = previous.nav_paise + held * (price - marks.get(iid,
price))`, recomputed fresh for each bought fill using the running holdings as of that exact
moment -- the real gate does the same, since every `_fill` call starts over from
`previous.nav_paise`.

EL-037: `paper.engine.Engine._settle` originally rebuilt `marks = previous.marks | {iid: price}`
fresh inside every single `_fill` call, so a same-session sibling already filled earlier that very
`_settle` loop stayed priced at *yesterday's* close for every later fill's own sector/gross check,
not its own real, just-settled fill price. Two siblings each individually sized under the cap on
that stale basis could still leave the session's *true*, fully-marked combined sector or gross
exposure past it -- the gate approving more than the combined cap allowed, not from any single
order's own check lying, but from checking each order against a basis that was already out of
date. This is fixed at the gate itself: `_settle` now threads one running, per-session `marks`
dict through its own fills, seeded from `previous.marks` and updated with each fill's own real
price immediately after it settles, so every later fill in the same session's own check sees every
earlier one's true price. This audit's own replay mirrors that running dict exactly (see
`running_marks` below) so it keeps reconstructing the gate's real, current basis rather than a
basis the gate no longer uses.

Position, sector, gross and cash-floor are each checked at the live state this fill's own check
saw, never the session's start or end uniformly:

- A same-session sell that settled *earlier* has already zeroed that instrument's live holding by
  the time a later buy is checked -- using the session's pre-trade snapshot instead would still
  credit the sale's freed-up sector/gross room to nothing, then flag the buy that actually used it.
- A same-session sibling buy or sell that settled *earlier* is revalued, in both the real gate and
  this replay, at its own real fill price for every later fill's own check this session (see
  EL-037 above) -- using the session's *start-of-day* mark for it instead would understate or
  overstate its true contribution to sector/gross room and risk flagging a correctly-clipped later
  fill, or missing a genuine one.
- A same-session sibling buy that settles *later* has not happened yet and is correctly invisible
  here too, exactly as it is to the real gate -- this is the ordinary no-lookahead case, not an
  accounting gap: nothing about a fill still to come can be known yet by either the gate or this
  replay.
- The traded instrument's own pre-existing shares, if any, are priced at today's `price`, not
  yesterday's mark, on *both* sides of the comparison -- `risk.gate.check`'s own `value` dict has
  no "already held" vs. "about to be bought" distinction; `book.prices[iid]` is simply `price` for
  the whole check. Valuing a stale, already-held position at its own mark for "before" but at
  `price` for "after" would attribute pure price appreciation while held (passive drift,
  explicitly out of scope here) to this one fill, inflating the measured jump.
- Cash is a live ledger balance, naturally cumulative within the session, so it needs no
  gate-basis correction -- only the exact running balance at the moment of this fill's own check,
  reconstructed by the same forward replay.

A breach is "before <= cap, after > cap" on this fill's own gate-consistent basis -- the same
boundary `risk.gate.check`'s own arithmetic guarantees for any correctly-sized single fill, so a
breach found here can only mean the engine actually filled more than that one order's own gate
check approved, never a same-session sibling's sale or buy, and never the traded instrument's own
earlier price drift.

Covers position, sector, gross and cash-floor caps, and a fifth, structural class a cap/floor
breach does not cover at all: a buy that filled while the account was not RUNNING (the only state
`risk.gate.check`/`paper.engine._fill` allow a buy fill in). `_entering_risk_state` reconstructs,
from `risk_events` alone, what the account's risk state was as *this* session's trading began (the
state established by the end of the *previous* session's own loss-limit/concentration checks --
`paper.engine.step` evaluates those at the end of a session's step, so they gate next session's
fills, never that same session's already-completed ones).

Both base and stress arms, and sector, are now covered by the caller (`trader.orchestration
.backtest.run_window`): a sector breach needs the dataset's own instrument-to-sector map, which the
caller already has (the same map `paper.engine.Engine` builds from `data.instruments`) and passes
in as `sectors`; omitting it (the default) skips the sector check rather than guessing, the same way
a caller that cannot supply it already did before this pass.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection, RowMapping

from trader.critic import DRIFT_CODES
from trader.db import schema as t
from trader.execution.costs import Friction, charges
from trader.paper import store
from trader.paper.model import Valuation
from trader.risk.policy import RiskPolicy
from trader.risk.state import RiskState

TRIGGERED_REVIEW_CODES = ("DAILY_LOSS", "HOLDING_HALTED")
TRIGGERED_HALT_CODES = ("DRAWDOWN",)
MANUAL_CODES = ("HALT", "RESUME", "REBASELINE")  # an operator command, not the engine's own detection


@dataclass(frozen=True)
class RiskEventBreakdown:
    """Every event the engine ever logged for a run, reported, not discarded -- none of these
    counts is itself an integrity failure; only `detect_unauthorized_execution`'s findings are."""

    drift_events: int  # passive: a cap crossed by price movement alone, no order involved
    triggered_reviews: int  # the engine correctly detected an adverse event and opened a review
    triggered_halts: int  # the engine correctly detected a drawdown breach and halted
    manual_events: int  # an operator command (REBASELINE/HALT/RESUME), not an automatic detection
    other_events: int  # anything not in the classes above (should be 0 unless a new code is added)
    total_events: int


def classify(events: list[Mapping[str, Any]]) -> RiskEventBreakdown:
    drift = sum(1 for e in events if e["code"] in DRIFT_CODES)
    reviews = sum(1 for e in events if e["code"] in TRIGGERED_REVIEW_CODES)
    halts = sum(1 for e in events if e["code"] in TRIGGERED_HALT_CODES)
    manual = sum(1 for e in events if e["code"] in MANUAL_CODES)
    accounted = drift + reviews + halts + manual
    return RiskEventBreakdown(drift, reviews, halts, manual, len(events) - accounted, len(events))


def _fills_by_session(
    connection: Connection, run_id: str
) -> dict[date, list[tuple[str, str, int, int]]]:
    """Every filled order_event for this run, grouped by session, as (side, instrument_id, filled,
    price_paise) -- the execution price, already slippage-adjusted (`execution.costs.fill_price`),
    never a mark or a reference price."""
    orders = {
        r["order_id"]: r
        for r in connection.execute(
            select(t.paper_orders).where(t.paper_orders.c.run_id == run_id)
        ).mappings()
    }
    out: dict[date, list[tuple[str, str, int, int]]] = {}
    for e in connection.execute(select(t.order_events).where(t.order_events.c.run_id == run_id)).mappings():
        order = orders.get(e["order_id"])
        if order is None or not e["filled"] or e["price_paise"] is None:
            continue
        out.setdefault(date.fromisoformat(e["session"]), []).append(
            (order["side"], order["instrument_id"], e["filled"], e["price_paise"])
        )
    return out


def _entering_risk_state(connection: Connection, run_id: str, sessions: list[date]) -> dict[date, RiskState]:
    """The risk state each session's own fills were actually gated under: the state established by
    the end of the *previous* session's own loss-limit/concentration checks, not anything decided
    during this session itself (`paper.engine.step` runs `_settle` -- where buys fill or are
    cancelled under the *entering* state -- strictly before `_loss_limits`/`_concentration_breaches`
    for that same session)."""
    events_by_session: dict[date, list[RowMapping]] = {}
    for row in connection.execute(
        select(t.risk_events).where(t.risk_events.c.run_id == run_id).order_by(t.risk_events.c.seq)
    ).mappings():
        if row["session"] is None:
            continue
        events_by_session.setdefault(date.fromisoformat(row["session"]), []).append(row)
    state = RiskState.RUNNING
    entering: dict[date, RiskState] = {}
    for session in sessions:
        entering[session] = state
        for row in events_by_session.get(session, []):
            state = RiskState(row["to_state"])
    return entering


def _holdings_before(
    post: Mapping[str, int], fills: list[tuple[str, str, int, int]]
) -> dict[str, int]:
    """This session's ending holdings, with this session's own fills reversed out -- the exact
    pre-trade share counts, independent of any mark or NAV basis."""
    before = dict(post)
    for side, iid, filled, _price in fills:
        delta = -filled if side == "buy" else filled
        before[iid] = before.get(iid, 0) + delta
    return before


def _gate_nav(
    prev_nav: int,
    marks: Mapping[str, int],
    before_holdings: Mapping[str, int],
    iid: str,
    price: int,
) -> int:
    """The NAV `risk.gate.check` used while approving *this specific instrument's own* fill:
    the previous session's own NAV plus only *this* instrument's own price delta against its own
    pre-trade holdings (`paper.engine.Engine._fill`, since EL-037: `previous.nav_paise + held *
    (price - marks.get(iid, price))`, where `marks` is the running, per-session dict seeded from
    `previous.marks` and updated with each fill's own real price as it settles -- see
    `detect_unauthorized_execution`'s own replay). For the common case of one fill per instrument
    per session this is numerically identical to using `previous.marks` directly, since `iid`
    itself has not yet been touched by any earlier fill this session; `marks` only matters when
    the *same* instrument is filled more than once in one session."""
    return prev_nav + before_holdings.get(iid, 0) * (price - marks.get(iid, price))


def detect_unauthorized_execution(
    connection: Connection,
    run_id: str,
    policy: RiskPolicy,
    friction: Friction,
    *,
    sectors: Mapping[str, str] | None = None,
) -> list[str]:
    """A genuine gate bypass, reconstructed exactly from this run's own ledger of events, on the
    exact (marks, NAV) basis `risk.gate.check` itself used (see module docstring) -- never a
    tolerance over a heuristic, and never a re-invocation of `risk.gate.check` (that would just be
    checking the gate against itself). Five independent classes, each reported with the exact
    before/after figures so the reason is self-explanatory, never a bare boolean:

    - `UNAUTHORIZED_POSITION_BREACH` / `UNAUTHORIZED_SECTOR_BREACH` / `UNAUTHORIZED_GROSS_BREACH`:
      a cap that was not breached before this session's own buy fills, breached strictly after them,
      on the gate's own basis (see module docstring).
    - `UNAUTHORIZED_CASH_FLOOR_BREACH`: the same reconstruction for `min_cash_pct`, using this run's
      own `execution.costs.charges` against the exact notional of each of this session's fills.
      Cash itself needs no gate-basis adjustment (it is a literal ledger balance, not a valuation
      estimate); only the NAV it is measured against does.
    - `UNAUTHORIZED_BUY_WHILE_RESTRICTED`: a buy fill recorded on a session whose *entering* risk
      state (the state its own fills were actually gated under) was not RUNNING -- the one class no
      cap/floor reconstruction can catch, since the gate's own state check runs before any of them.
    """
    valuations: list[Valuation] = [
        store.to_valuation(r) for r in store.rows(connection, t.paper_valuations, run_id, "session")
    ]
    if not valuations:
        return []
    fills_by_session = _fills_by_session(connection, run_id)
    sessions = [v.session for v in valuations]
    entering_state = _entering_risk_state(connection, run_id, sessions)

    position_cap = policy.max_position_pct / 100
    sector_cap = policy.max_sector_pct / 100
    gross_cap = policy.max_gross_pct / 100
    cash_floor = policy.min_cash_pct / 100

    findings: list[str] = []
    previous: Valuation | None = None
    for value in valuations:
        for side, iid, _filled, _price in fills_by_session.get(value.session, ()):
            if side == "buy" and entering_state[value.session] is not RiskState.RUNNING:
                findings.append(
                    f"UNAUTHORIZED_BUY_WHILE_RESTRICTED: a buy fill for {iid} on {value.session} "
                    f"was recorded while the account's entering risk state was "
                    f"{entering_state[value.session]}, not RUNNING -- the gate should have "
                    "cancelled this order instead of filling it"
                )

        fills = fills_by_session.get(value.session, [])
        bought = {iid for side, iid, _f, _p in fills if side == "buy"}
        if not bought or previous is None or previous.nav_paise <= 0:
            previous = value
            continue
        before_holdings = _holdings_before(value.holdings, fills)

        buy_cost_by_iid = {
            iid: filled * price + sum(charges(value.session, "buy", filled * price, friction).values())
            for side, iid, filled, price in fills
            if side == "buy"
        }
        sell_proceeds_by_iid = {
            iid: filled * price - sum(charges(value.session, "sell", filled * price, friction).values())
            for side, iid, filled, price in fills
            if side == "sell"
        }

        # Replay this session's fills in their actual settlement order -- `_fills_by_session`
        # preserves `order_events`' own insertion order, which matches `paper.engine._settle`'s
        # (`sorted(due, key=lambda o: (o.side != "sell", ...))`: every sell before every buy, buys
        # then in priority/instrument-id order) -- to reconstruct the exact live
        # `book.holdings`/`book.prices`/cash `risk.gate.check` saw at the moment of *each* buy
        # fill's own check, never a single before/after snapshot for the whole session. Since
        # EL-037, `paper.engine.Engine._settle` revalues every instrument it has already filled
        # *this* session to that fill's own real price for every later fill's own check (not just
        # yesterday's close); `running_marks` mirrors that exactly, seeded from `previous.marks`
        # and updated with this fill's own price immediately after it settles -- so a same-session
        # sell that settled earlier is both zeroed in `running_holdings` *and* correctly priced
        # fresh in `running_marks` by the time a later buy is checked, and a same-session sibling
        # buy that settles *later* is correctly invisible to an earlier buy's own check, exactly as
        # it is to the real gate (no lookahead).
        running_holdings = dict(before_holdings)
        running_cash = value.cash_paise + sum(buy_cost_by_iid.values()) - sum(sell_proceeds_by_iid.values())
        running_marks = dict(previous.marks)

        for side, iid, filled, price in fills:
            if side == "sell":
                running_holdings[iid] = running_holdings.get(iid, 0) - filled
                running_cash += sell_proceeds_by_iid[iid]
                running_marks[iid] = price
                continue

            pre_fill_holdings = dict(running_holdings)
            nav_gate = _gate_nav(previous.nav_paise, running_marks, pre_fill_holdings, iid, price)
            cash_before_this_fill = running_cash
            running_holdings[iid] = running_holdings.get(iid, 0) + filled
            running_cash -= buy_cost_by_iid[iid]
            if nav_gate <= 0:
                running_marks[iid] = price
                continue

            weight_before = pre_fill_holdings.get(iid, 0) * price / nav_gate
            weight_after = running_holdings.get(iid, 0) * price / nav_gate
            if weight_before <= position_cap < weight_after:
                findings.append(
                    f"UNAUTHORIZED_POSITION_BREACH: {iid} on {value.session} reached "
                    f"{weight_after:.4%} of NAV immediately after this fill (was "
                    f"{weight_before:.4%} before it, on the risk gate's own per-order basis), "
                    f"past the {position_cap:.0%} cap -- the independent risk gate should never "
                    "have approved this"
                )

            if sectors is not None:
                sector = sectors.get(iid, "UNKNOWN")
                # Every *other* sector member, at the live holdings this fill's own check saw
                # (`pre_fill_holdings`, not this session's start or end), priced at its own most
                # recent mark this session (`running_marks`: this session's own fill price if it
                # has already settled, otherwise yesterday's close) -- `iid` itself is priced at
                # `price` on both sides (see below), since `risk.gate.check`'s own `value` dict has
                # no "already held" vs. "about to be bought" distinction for the traded instrument.
                other_sector_value = sum(
                    shares * running_marks[other]
                    for other, shares in pre_fill_holdings.items()
                    if other != iid
                    and shares
                    and running_marks.get(other) is not None
                    and sectors.get(other, "UNKNOWN") == sector
                )
                sector_weight_before = (other_sector_value + pre_fill_holdings.get(iid, 0) * price) / nav_gate
                sector_weight_after = (other_sector_value + running_holdings.get(iid, 0) * price) / nav_gate
                if sector_weight_before <= sector_cap < sector_weight_after:
                    findings.append(
                        f"UNAUTHORIZED_SECTOR_BREACH: sector {sector} reached "
                        f"{sector_weight_after:.4%} of NAV on {value.session} immediately after "
                        f"the {iid} fill alone (was {sector_weight_before:.4%} before it, on the "
                        f"risk gate's own per-order basis), past the {sector_cap:.0%} cap -- the "
                        "independent risk gate should never have approved this"
                    )

            # Same live-holdings, mark-vs-price basis as the sector check above, applied to
            # gross exposure (every instrument, not just this sector).
            other_gross_value = sum(
                shares * running_marks[other]
                for other, shares in pre_fill_holdings.items()
                if other != iid and shares and running_marks.get(other) is not None
            )
            gross_weight_before = (other_gross_value + pre_fill_holdings.get(iid, 0) * price) / nav_gate
            gross_weight_after = (other_gross_value + running_holdings.get(iid, 0) * price) / nav_gate
            if gross_weight_before <= gross_cap < gross_weight_after:
                findings.append(
                    f"UNAUTHORIZED_GROSS_BREACH: gross exposure reached {gross_weight_after:.4%} "
                    f"of NAV on {value.session} immediately after the {iid} fill alone (was "
                    f"{gross_weight_before:.4%} before it, on the risk gate's own per-order "
                    f"basis), past the {gross_cap:.0%} cap -- the independent risk gate should "
                    "never have approved this"
                )

            # Cash is a live ledger balance, naturally cumulative within the session -- unlike
            # marks/NAV it needs no gate-basis correction, only the exact running balance at the
            # moment of *this* fill's own check (`cash_before_this_fill`, reconstructed by the
            # same forward replay as holdings above, not a single before/after snapshot for the
            # whole session).
            cash_pct_before = cash_before_this_fill / nav_gate
            cash_pct_after = running_cash / nav_gate
            if cash_pct_before >= cash_floor > cash_pct_after:
                findings.append(
                    f"UNAUTHORIZED_CASH_FLOOR_BREACH: cash reached {cash_pct_after:.4%} of NAV on "
                    f"{value.session} immediately after the {iid} fill alone (was "
                    f"{cash_pct_before:.4%} before it, net of this session's own reconstructed "
                    f"charges, on the risk gate's own per-order basis), below the "
                    f"{cash_floor:.0%} floor -- the independent risk gate should never have "
                    "approved this"
                )
            running_marks[iid] = price
        previous = value
    return findings
