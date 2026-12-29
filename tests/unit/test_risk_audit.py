"""M5 Section 1 hardening: an independent review of 0a1a3ca asked for the prior 1.5x
end-of-session heuristic in `risk_audit.detect_unauthorized_execution` to be replaced with an
exact, independently reconstructed pre/post-fill audit, covering position, sector, gross and
cash-floor caps plus a buy filled while the account was restricted, and tested at the precise
policy boundary rather than only with a wide margin.

These tests build a disposable database directly, inserting exactly the rows a breach (or a
merely-drifting control) would produce, rather than running the real paper engine: the engine's own
`risk.gate.check` structurally prevents every one of these breaches from happening for real (a buy
that would push a cap is clipped or cancelled before it ever fills), which is exactly why an
independent, ledger-level audit -- one that never re-invokes the gate it is checking -- is worth
having and worth testing directly at the boundary the gate is supposed to enforce.

Every cap-boundary test below carries an explicit `S0` valuation before the session with the buy
fill under test: the audit's basis is the *previous* session's own NAV and marks (mirroring
`risk.gate.check`'s own per-order accounting -- see `risk_audit`'s module docstring), so a test
with no prior valuation at all has no basis to check its one fill against and is silently skipped,
not silently passed. `S0`'s holdings/marks represent "yesterday's close": whatever was already
held going into the session under test, at the mark the gate itself would have seen, with the
instrument under test always starting from zero so `_holdings_before` isolates the test cleanly on
the after-fill side of the boundary (unchanged from before this basis was made explicit).

Exercises the founder-approved synthetic-test-v2 policy (D-09: target_position_pct=8%,
max_position_pct=10%, max_sector_pct=25%, max_gross_pct=90%, min_cash_pct=10%) throughout, per the
review's instruction to keep risk limits unchanged and test against the real approved policy.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from sqlalchemy import create_engine, insert

from trader.db import schema as t
from trader.execution.costs import Friction
from trader.orchestration import risk_audit
from trader.risk.policy import load_policy

POLICY = load_policy(Path(__file__).resolve().parents[2] / "configs" / "risk" / "synthetic-test-v2.yaml")
FRICTION = Friction()
RUN = "run-1"
S0 = date(2025, 12, 31)  # "yesterday's close", the basis every cap-boundary test's buy is checked against
S1 = date(2026, 1, 2)
S2 = date(2026, 1, 5)
NAV = 100_000_000  # nav basis held fixed at 100,000,000 paise throughout, so every cap's boundary
# in paise lines up with a round percentage of it: 10% = 10,000,000; 25% = 25,000,000; 90% = 90,000,000.


def _engine():
    engine = create_engine("sqlite://")
    t.metadata.create_all(engine)
    return engine


def _valuation(engine, *, session, cash, market_value, holdings, marks, receivable=0, risk_seq=0):
    with engine.begin() as c:
        c.execute(
            insert(t.paper_valuations).values(
                run_id=RUN,
                session=str(session),
                cash_paise=cash,
                receivable_paise=receivable,
                market_value_paise=market_value,
                nav_paise=cash + receivable + market_value,
                peak_paise=cash + receivable + market_value,
                drawdown=0.0,
                daily_return=None,
                stale=0,
                holdings_json=json.dumps(holdings),
                marks_json=json.dumps(marks),
                risk_seq=risk_seq,
            )
        )


def _order(engine, *, order_id, instrument_id, side, quantity, price, session=S1):
    with engine.begin() as c:
        c.execute(
            insert(t.paper_orders).values(
                order_id=order_id,
                run_id=RUN,
                decision_id=f"d-{order_id}",
                instrument_id=instrument_id,
                side=side,
                quantity=quantity,
                price_paise=price,
                adv_paise=10_000_000_000,
                priority=0,
                created_session=str(session),
                expires_session=str(session),
            )
        )


def _fill(engine, *, order_id, session, filled, price):
    with engine.begin() as c:
        c.execute(
            insert(t.order_events).values(
                run_id=RUN,
                order_id=order_id,
                session=str(session),
                status="FILLED",
                remaining=0,
                filled=filled,
                price_paise=price,
                reason="",
                actor="system:engine",
                at=f"{session}T00:00:00",
            )
        )


def _risk_event(engine, *, session, from_state, to_state, code):
    with engine.begin() as c:
        c.execute(
            insert(t.risk_events).values(
                run_id=RUN,
                session=str(session),
                from_state=from_state,
                to_state=to_state,
                code=code,
                actor="system:engine",
                reason="test",
                rebaseline=0,
                at=f"{session}T00:00:00",
            )
        )


def _buy_from_flat(engine, *, instrument_id, shares, price, session=S1, order_id="o1"):
    """The common shape every cap test below uses: this instrument held zero shares before this
    session, and a single buy fill this session brought it to `shares` -- so `_holdings_before`
    reconstructs a pre-fill weight of exactly zero for it, regardless of what nav_before works out
    to, isolating the test on the after-fill side of the boundary."""
    _order(engine, order_id=order_id, instrument_id=instrument_id, side="buy", quantity=shares, price=price,
           session=session)  # fmt: skip
    _fill(engine, order_id=order_id, session=session, filled=shares, price=price)


# -- position cap, tested at the exact boundary -----------------------------------------------


def test_a_position_exactly_at_the_cap_after_a_buy_is_not_flagged():
    engine = _engine()
    shares = 100_000  # 100_000 * 100 paise = 10,000,000 paise = exactly 10% of NAV = the cap
    _valuation(engine, session=S0, cash=NAV, market_value=0, holdings={}, marks={})
    _buy_from_flat(engine, instrument_id="A", shares=shares, price=100)
    _valuation(engine, session=S1, cash=NAV - shares * 100, market_value=shares * 100,
               holdings={"A": shares}, marks={"A": 100})  # fmt: skip
    assert risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION) == []


def test_one_share_past_the_position_cap_after_a_buy_is_flagged():
    engine = _engine()
    shares = 100_001  # one share past the 100,000-share boundary above
    _valuation(engine, session=S0, cash=NAV, market_value=0, holdings={}, marks={})
    _buy_from_flat(engine, instrument_id="A", shares=shares, price=100)
    _valuation(engine, session=S1, cash=NAV - shares * 100, market_value=shares * 100,
               holdings={"A": shares}, marks={"A": 100})  # fmt: skip
    findings = risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION)
    assert any(f.startswith("UNAUTHORIZED_POSITION_BREACH") for f in findings)


def test_passive_price_drift_past_the_position_cap_with_no_fill_is_not_flagged():
    """The same breach as above, but with no buy fill this session at all -- the weight crossed
    the cap purely because the price moved. `classify()` (unchanged) still counts this as a
    POSITION_DRIFT risk_event; this audit must not also call it unauthorized."""
    engine = _engine()
    shares = 100_001
    _valuation(engine, session=S1, cash=NAV - shares * 100, market_value=shares * 100,
               holdings={"A": shares}, marks={"A": 100})  # fmt: skip
    assert risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION) == []


# -- sector cap, isolated from the position cap by spreading the buy across sectors ------------


def test_a_sector_cap_breach_is_flagged_even_though_the_instrument_itself_stays_under_its_own_position_cap():
    engine = _engine()
    # B already holds 20% of NAV in sector TECH, bought in an earlier session (not today, so it is
    # excluded from `bought` and never itself checked for a position breach here).
    pre_existing_shares = 200_000  # 200_000 * 100 = 20,000,000 paise = 20% of NAV
    a_shares = 50_001  # 50_001 * 100 = 5,000,100 paise = 5.0001% of NAV on its own -- well under
    # the 10% position cap -- but combined with B's pre-existing 20%, sector TECH reaches 25.0001%,
    # just past the 25% sector cap.
    _valuation(
        engine, session=S0, cash=NAV - pre_existing_shares * 100, market_value=pre_existing_shares * 100,
        holdings={"B": pre_existing_shares}, marks={"B": 100},
    )  # fmt: skip
    _buy_from_flat(engine, instrument_id="A", shares=a_shares, price=100)
    total_market_value = pre_existing_shares * 100 + a_shares * 100
    _valuation(
        engine, session=S1, cash=NAV - total_market_value, market_value=total_market_value,
        holdings={"A": a_shares, "B": pre_existing_shares}, marks={"A": 100, "B": 100},
    )
    findings = risk_audit.detect_unauthorized_execution(
        engine.connect(), RUN, POLICY, FRICTION, sectors={"A": "TECH", "B": "TECH"}
    )
    assert any(f.startswith("UNAUTHORIZED_SECTOR_BREACH") for f in findings)
    assert not any(f.startswith("UNAUTHORIZED_POSITION_BREACH") for f in findings)


def test_a_sector_breach_is_never_reported_when_the_caller_has_no_sector_map():
    """A caller that cannot supply the dataset's instrument-to-sector map (documented as a known
    scope limit before this pass) gets no false negative disguised as a pass: the sector check is
    skipped outright, not silently assumed clean -- position, gross and cash-floor are still
    checked. This test exercises the exact breach shape above with `sectors` omitted."""
    engine = _engine()
    pre_existing_shares = 200_000
    a_shares = 50_001
    _valuation(
        engine, session=S0, cash=NAV - pre_existing_shares * 100, market_value=pre_existing_shares * 100,
        holdings={"B": pre_existing_shares}, marks={"B": 100},
    )  # fmt: skip
    _buy_from_flat(engine, instrument_id="A", shares=a_shares, price=100)
    total_market_value = pre_existing_shares * 100 + a_shares * 100
    _valuation(
        engine, session=S1, cash=NAV - total_market_value, market_value=total_market_value,
        holdings={"A": a_shares, "B": pre_existing_shares}, marks={"A": 100, "B": 100},
    )
    findings = risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION)
    assert not any(f.startswith("UNAUTHORIZED_SECTOR_BREACH") for f in findings)


def test_a_same_session_sell_frees_sector_room_a_same_session_buy_then_legitimately_uses():
    """`paper.engine._settle` always settles every sell before every buy
    (`sorted(due, key=lambda o: (o.side != "sell", ...))`), so by the time a buy's own gate check
    runs, an earlier same-session sell of a *different* sector member has already zeroed that
    member's live ledger holding -- `risk.gate.check`'s own `value` dict reads `book.holdings`,
    the live ledger, not a pre-session snapshot. B starts this session holding 20% of NAV in
    sector TECH and sells out of it entirely; A then buys into TECH, reaching only 5.0001% of NAV
    on its own -- nowhere near the 25% cap once B's sale is accounted for. Basing the sector
    baseline on B's *pre*-session size instead (crediting none of the room its sale freed up)
    would wrongly value TECH at 20% (B, stale) + 5.0001% (A) = 25.0001%, just past the cap, and
    flag A's buy for a breach it never caused -- this was a real false positive this audit
    produced before the live-ledger replay fix (seen first on a real backtest's own sector-cap
    findings, M5 Section 1)."""
    engine = _engine()
    pre_existing_shares = 200_000  # 200_000 * 100 = 20,000,000 paise = 20% of NAV, in TECH
    a_shares = 50_001  # the same "well under its own 10% position cap" size as the tests above
    _valuation(
        engine, session=S0, cash=NAV - pre_existing_shares * 100, market_value=pre_existing_shares * 100,
        holdings={"B": pre_existing_shares}, marks={"B": 100},
    )  # fmt: skip
    _order(engine, order_id="s1", instrument_id="B", side="sell", quantity=pre_existing_shares, price=100)
    _fill(engine, order_id="s1", session=S1, filled=pre_existing_shares, price=100)
    _buy_from_flat(engine, instrument_id="A", shares=a_shares, price=100)
    _valuation(
        engine, session=S1, cash=NAV - a_shares * 100, market_value=a_shares * 100,
        holdings={"A": a_shares}, marks={"A": 100},
    )
    findings = risk_audit.detect_unauthorized_execution(
        engine.connect(), RUN, POLICY, FRICTION, sectors={"A": "TECH", "B": "TECH"}
    )
    assert findings == []


# -- gross cap -------------------------------------------------------------------------------


def test_a_buy_that_pushes_gross_exposure_past_its_cap_is_flagged():
    engine = _engine()
    shares = 920_000  # 920_000 * 100 = 92,000,000 paise = 92% of NAV, past the 90% gross cap
    # (this single-instrument shape also breaches the 10% position cap -- both are real breaches
    # and both are expected to be reported; this test only asserts the gross one is among them).
    _valuation(engine, session=S0, cash=NAV, market_value=0, holdings={}, marks={})
    _buy_from_flat(engine, instrument_id="A", shares=shares, price=100)
    _valuation(engine, session=S1, cash=NAV - shares * 100, market_value=shares * 100,
               holdings={"A": shares}, marks={"A": 100})  # fmt: skip
    findings = risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION)
    assert any(f.startswith("UNAUTHORIZED_GROSS_BREACH") for f in findings)


def test_passive_drift_past_the_gross_cap_with_no_fill_is_not_flagged():
    engine = _engine()
    shares = 920_000
    _valuation(engine, session=S1, cash=NAV - shares * 100, market_value=shares * 100,
               holdings={"A": shares}, marks={"A": 100})  # fmt: skip
    assert risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION) == []


# -- cash floor --------------------------------------------------------------------------------


def test_a_buy_that_pushes_cash_below_the_floor_is_flagged():
    engine = _engine()
    shares = 910_000  # leaves cash at 9% of NAV, past the 10% floor
    _valuation(engine, session=S0, cash=NAV, market_value=0, holdings={}, marks={})
    _buy_from_flat(engine, instrument_id="A", shares=shares, price=100)
    _valuation(engine, session=S1, cash=NAV - shares * 100, market_value=shares * 100,
               holdings={"A": shares}, marks={"A": 100})  # fmt: skip
    findings = risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION)
    assert any(f.startswith("UNAUTHORIZED_CASH_FLOOR_BREACH") for f in findings)


# -- a buy filled while the account was not RUNNING -----------------------------------------


def test_a_buy_filled_while_the_entering_risk_state_was_restricted_is_flagged():
    """S1 ends with the engine opening a RISK_REVIEW (recorded against S1 itself, since that is the
    session on which the breach was discovered) -- so S2's fills, entering under that restriction,
    should never have happened."""
    engine = _engine()
    _valuation(engine, session=S1, cash=NAV, market_value=0, holdings={}, marks={})
    _risk_event(engine, session=S1, from_state="RUNNING", to_state="RISK_REVIEW", code="DAILY_LOSS")
    _buy_from_flat(engine, instrument_id="A", shares=10, price=100, session=S2, order_id="o2")
    _valuation(engine, session=S2, cash=NAV - 1_000, market_value=1_000, holdings={"A": 10}, marks={"A": 100})
    findings = risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION)
    assert any(f.startswith("UNAUTHORIZED_BUY_WHILE_RESTRICTED") for f in findings)


def test_a_fill_in_the_same_session_the_restriction_is_first_decided_is_not_flagged():
    """The risk event and the fill both land on S1: the fill happened while the account was still
    RUNNING (the engine's own `_settle` runs before `_loss_limits`/`_concentration_breaches` each
    session), and the restriction decided at the end of S1 only gates S2 onward."""
    engine = _engine()
    _buy_from_flat(engine, instrument_id="A", shares=10, price=100, session=S1, order_id="o1")
    _risk_event(engine, session=S1, from_state="RUNNING", to_state="RISK_REVIEW", code="DAILY_LOSS")
    _valuation(engine, session=S1, cash=NAV - 1_000, market_value=1_000, holdings={"A": 10}, marks={"A": 100})
    findings = risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION)
    assert not any(f.startswith("UNAUTHORIZED_BUY_WHILE_RESTRICTED") for f in findings)


def test_a_run_with_no_valuations_is_silently_clean():
    engine = _engine()
    assert risk_audit.detect_unauthorized_execution(engine.connect(), RUN, POLICY, FRICTION) == []
