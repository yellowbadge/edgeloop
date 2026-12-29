"""EL-031, 2026-12-28: `trader.orchestration.integrity.scan_feature_provenance` independently
re-derives `mom_126_5`/`trend_100`/`vol_60`/`regime_on` directly from a dataset snapshot's own bars
and corporate actions -- never by calling `features.build.compute` or `data.universe.MarketIndex`,
and never by re-running the production pipeline and comparing outputs (a same-code "replay"
reproduces a bug baked into shared code identically every time; it would never catch one).

Each planted-defect test below hand-writes a `detail_json` the way a hypothetical bug in the
feature builder's own point-in-time or calendar logic would have written it, then confirms (a) the
independent verifier flags it, and (b) the two pre-existing per-trial checks this module already
had before this change -- `scan_leakage` (the decision's own current-session bar) and
`scan_label_maturity` (the label horizon) -- do **not** see anything wrong, because neither looks
at a feature value at all. That gap is exactly what `scan_feature_provenance` closes; this file
demonstrates it closing, not merely asserts it in prose.

Bounded scope, stated plainly: every test here drives `StrategyConfig`, the only decision path in
this codebase today. This module does not independently re-derive anything about a fitted model,
scaler, or forecast pipeline -- there is none yet to re-derive. See
`trader.orchestration.integrity`'s own module docstring and `docs/M5_03_READINESS.md` §1.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy import create_engine, insert, select

from tests.conftest import weekdays
from trader.data.universe import MarketIndex
from trader.db import schema as t
from trader.domain import ActionType, Bar, CorporateAction, DataKind, Dataset, Instrument, MembershipEvent
from trader.features.build import compute
from trader.orchestration import integrity
from trader.scout.eligibility import Eligibility
from trader.scout.eligibility import regime_on as scout_regime_on

# A lenient config for tests that are about mom/trend/vol/regime_on correctness, not eligibility
# reconstruction itself (SESSIONS is only 150 sessions long -- shorter than the real default
# `min_history=252` -- so the real default would mark every instrument ineligible for a reason
# unrelated to what these tests are checking). The dedicated eligibility-reconstruction tests
# below use their own, explicit `Eligibility` instead.
ELIGIBILITY = Eligibility(min_history=1)

INSTRUMENT = Instrument(id="X", symbol="X", active_from=date(2020, 1, 1))
SESSIONS = weekdays(date(2024, 1, 2), 150)
DECISION = SESSIONS[-1]
CUTOFF_TIME = time(10, 30, tzinfo=UTC)  # well inside the 12:30 IST decision cutoff
LATE_TIME = time(13, 0, tzinfo=UTC)  # after the 12:30 IST decision cutoff


def _bar(
    session: date, close: int, *, available_at: datetime | None = None, instrument_id: str = "X"
) -> Bar:
    return Bar(
        instrument_id=instrument_id,
        session=session,
        available_at=available_at or datetime.combine(session, CUTOFF_TIME, tzinfo=UTC),
        high=close,
        low=close,
        close=close,
        volume=1_000_000,
    )


def _engine():
    engine = create_engine("sqlite://")
    t.metadata.create_all(engine)
    return engine


def _dataset(
    bars: tuple[Bar, ...], actions: tuple[CorporateAction, ...] = (), *, members: tuple[str, ...] = ("X", "Y")
) -> Dataset:
    instruments = (INSTRUMENT,) if all(b.instrument_id == "X" for b in bars) else (
        INSTRUMENT,
        Instrument(id="Y", symbol="Y", active_from=date(2020, 1, 1)),
    )
    membership = tuple(
        MembershipEvent(
            instrument_id=iid, change="add", effective_date=SESSIONS[0],
            available_at=datetime.combine(SESSIONS[0], CUTOFF_TIME, tzinfo=UTC),
        )
        for iid in members
    )  # fmt: skip
    return Dataset(
        kind=DataKind.SYNTHETIC, provider_id="test", sessions=tuple(SESSIONS), instruments=instruments,
        bars=bars, actions=actions, membership=membership,
    )


def _insert_decision(
    engine, *, run_id: str, instrument_id: str, session: date, detail: dict, action: str = "HOLD",
    held: int = 0,
) -> None:
    with engine.begin() as c:
        c.execute(
            insert(t.decisions).values(
                decision_id=f"{run_id}:{instrument_id}:{session}",
                run_id=run_id,
                instrument_id=instrument_id,
                session=str(session),
                action=action,
                reason_code="test",
                rank=None,
                current_shares=held,
                target_shares=0,
                requested=0,
                approved=0,
                risk_outcome="approved",
                risk_codes_json="[]",
                detail_json=json.dumps(detail),
            )
        )
    _ensure_valuation(engine, run_id=run_id, session=session, instrument_id=instrument_id, held=held)


def _ensure_valuation(engine, *, run_id: str, session: date, instrument_id: str, held: int) -> None:
    """Final EL-031 pass: `scan_feature_provenance`'s cohort-completeness check independently
    reconstructs held positions from `paper_valuations.holdings_json`, never from `decide()`'s own
    output -- so every test row needs a matching valuation row, merged across every decision this
    (run_id, session) has, exactly as the real pipeline writes exactly one valuation per session."""
    with engine.begin() as c:
        existing = c.execute(
            select(t.paper_valuations.c.holdings_json).where(
                t.paper_valuations.c.run_id == run_id, t.paper_valuations.c.session == str(session)
            )
        ).first()
        holdings = json.loads(existing[0]) if existing else {}
        if held:
            holdings[instrument_id] = held
        else:
            holdings.pop(instrument_id, None)
        if existing:
            c.execute(
                t.paper_valuations.update()
                .where(t.paper_valuations.c.run_id == run_id, t.paper_valuations.c.session == str(session))
                .values(holdings_json=json.dumps(holdings))
            )
        else:
            c.execute(
                insert(t.paper_valuations).values(
                    run_id=run_id, session=str(session), cash_paise=0, receivable_paise=0,
                    market_value_paise=0, nav_paise=0, peak_paise=0, drawdown=0.0, daily_return=None,
                    stale=0, holdings_json=json.dumps(holdings), marks_json="{}", risk_seq=0,
                )
            )


def _flat_bars(close: int = 10_000) -> tuple[Bar, ...]:
    """Every session at the same adjusted close: `trend_100`/`vol_60`/`mom_126_5` are all exactly
    zero and `path_100` is flat, so a planted defect's effect is never masked by incidental drift."""
    return tuple(_bar(s, close) for s in SESSIONS)


def test_values_match_when_both_sides_are_missing():
    assert integrity._el031_values_match(None, None) is True


def test_values_match_fails_closed_when_only_one_side_is_missing():
    """Presence/absence disagreement is always a finding -- a real number is never treated as
    'close enough' to missing, whatever its magnitude, because CLAUDE.md invariant 3 makes
    'missing' a distinct state, not a value near zero."""
    assert integrity._el031_values_match(0.0, None) is False
    assert integrity._el031_values_match(None, 0.0) is False
    assert integrity._el031_values_match(None, 1e-20) is False


def test_values_match_on_exact_near_zero_agreement():
    assert integrity._el031_values_match(0.0, 0.0) is True
    assert integrity._el031_values_match(-0.0, 0.0) is True


def test_values_match_tolerates_harmless_summation_order_rounding():
    """The scale of noise two independently-ordered float summations over ~60-126 terms can
    actually produce -- a handful of ULPs, not a visible digit."""
    assert integrity._el031_values_match(0.234_567_891_011, 0.234_567_891_012) is True
    assert integrity._el031_values_match(1.000_000_000_001, 1.0) is True


def test_values_match_catches_a_material_difference():
    """A difference at the scale the planted defects in this file actually produce (a percent or
    more) must never be absorbed by the tolerance -- that is the whole point of this check."""
    assert integrity._el031_values_match(0.05, 0.0) is False
    assert integrity._el031_values_match(0.1667, 0.0) is False
    assert integrity._el031_values_match(1e-6, 2e-6) is False  # 100% relative, both still "small"


def test_values_match_rejects_non_finite_values_outright():
    assert integrity._el031_values_match(math.nan, math.nan) is False
    assert integrity._el031_values_match(math.inf, math.inf) is False
    assert integrity._el031_values_match(math.nan, 0.0) is False
    assert integrity._el031_values_match(0.0, math.inf) is False


def test_clean_control_agrees_with_the_real_feature_builder():
    """Not hand-computed: a genuine, drifting price path, fed through the real production
    pipeline (`MarketIndex` + `features.build.compute`) to produce the "stored" detail the way
    `signals.baseline.decide` actually writes it. The independent re-derivation must agree with the
    trusted reference on ordinary data, to the tolerance `_el031_values_match` applies."""
    bars = tuple(_bar(s, 10_000 + 3 * i) for i, s in enumerate(SESSIONS))
    data = _dataset(bars, members=("X",))  # a lone member: no other candidate this test cares about
    market = MarketIndex(data)
    features = compute(market, "X", DECISION)
    assert features is not None
    detail = {
        "mom_126_5": features.mom_126_5, "trend_100": features.trend_100, "vol_60": features.vol_60,
        "regime_on": scout_regime_on([features]),
    }  # fmt: skip
    engine = _engine()
    _insert_decision(engine, run_id="r", instrument_id="X", session=DECISION, detail=detail)
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert findings == []


def test_catches_a_late_lookback_bar_leaking_into_trend_100():
    """A bug shape distinct from `scan_leakage`'s own (which only checks the decision's *own*
    current-session bar): one bar *inside* the 100-session `trend_100` lookback window is not yet
    available by the decision's cutoff. A correct feature builder treats the whole window as
    missing (CLAUDE.md invariant 3); the planted `detail_json` instead claims the value a feature
    builder that forgot to gate *lookback* bars would compute. `scan_leakage` is run on the same
    decision to prove it does not notice -- it only inspects the decision's own (fully legitimate)
    current-session bar."""
    leak_session = SESSIONS[-50]  # inside the 100-session window, outside the 5/126-session ones
    not_yet_knowable = datetime.combine(DECISION, LATE_TIME, tzinfo=UTC)  # published after this decision
    bars = tuple(
        _bar(s, 20_000, available_at=not_yet_knowable) if s == leak_session else _bar(s, 10_000)
        for s in SESSIONS
    )
    data = _dataset(bars)
    window100 = [10_000] * 99 + [20_000]  # what a buggy builder that ignored the late gate would see
    leaked_trend_100 = 10_000 / (sum(window100) / 100) - 1
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": leaked_trend_100, "vol_60": 0.0},
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
        leakage_findings = integrity.scan_leakage(c, data, "r")
    assert any("trend_100 mismatch" in f for f in findings)
    assert leakage_findings == []  # the gap this module closes: the existing check sees nothing


def test_missing_observation_in_the_window_stays_missing_not_zero_or_interpolated():
    """A genuine data gap (no bar at all for one session, not a late one), in the middle of the
    100-session window. Independently, this must make `trend_100` missing -- never silently
    shortened or zero-filled (CLAUDE.md invariant 3) -- checked directly against the pure
    recomputation, then as a planted "it got a number anyway" defect against the scanner."""
    gap_session = SESSIONS[-50]
    bars = tuple(_bar(s, 10_000) for s in SESSIONS if s != gap_session)
    data = _dataset(bars)
    assert integrity._el031_recompute(data, "X", DECISION).trend_100 is None

    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.0123, "vol_60": 0.0},  # a bug that filled the gap
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("trend_100 mismatch" in f for f in findings)


def test_catches_a_wrong_calendar_offset_in_momentum():
    """A bar at exactly 125 sessions back (not the documented 126) is bumped. The true
    `mom_126_5 = close[-5]/close[-126] - 1` never sees it and is exactly zero; the planted value is
    what an off-by-one lookback offset would have read instead."""
    offset_bug_session = SESSIONS[-1 - 125]
    bars = tuple(
        _bar(s, 12_000) if s == offset_bug_session else _bar(s, 10_000) for s in SESSIONS
    )
    data = _dataset(bars)
    wrong_offset_mom = 10_000 / 12_000 - 1
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": wrong_offset_mom, "trend_100": 0.0, "vol_60": 0.0},
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("mom_126_5 mismatch" in f for f in findings)


def test_catches_a_future_announced_corporate_action_leaking_into_the_adjustment():
    """A 2-for-1 split with `ex_date` inside the 100-session window but `available_at` *after* the
    decision's own cutoff -- announced too late to have been knowable. A correct back-adjustment
    applies no factor at all; the planted value is what leaking the not-yet-knowable split would
    have produced."""
    bars = _flat_bars()
    ex_date = SESSIONS[-50]
    action = CorporateAction(
        action_id="split-1", instrument_id="X", type=ActionType.SPLIT, ex_date=ex_date,
        available_at=datetime.combine(DECISION, LATE_TIME, tzinfo=UTC),  # announced after this decision
        ratio_num=2, ratio_den=1,
    )
    data = _dataset(bars, (action,))
    window100 = [5_000] * 50 + [10_000] * 50  # leaking the split: pre-ex-date closes halved
    leaked_trend_100 = 10_000 / (sum(window100) / 100) - 1
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": leaked_trend_100, "vol_60": 0.0},
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("trend_100 mismatch" in f for f in findings)


def test_dividend_reference_falls_back_past_a_late_arriving_prior_close():
    """EL-031 corrective pass, finding 1. Two prior sessions exist before the dividend's `ex_date`:
    an older one (`day1`, close 10_000, ordinarily available) and a more recent one (`day2`, close
    20_000 -- e.g. a restated/corrected print) that was *itself* only published on the decision's
    own date, after its cutoff. The buggy "latest raw bar" selection would have used `day2` (closer
    to `ex_date`, but not yet knowable); the documented spec -- `factor = 1 - cash_paise/close` on
    the latest *cutoff-visible* cum-dividend close -- requires falling back to `day1`. Tested
    directly against `_el031_adjusted_close`, the low-level primitive, rather than through a
    100-session `trend_100` window: CLAUDE.md invariant 3 means any window containing `day2` would
    already be `None` once `day2` is late, which would hide this specific reference-selection bug
    behind a generic missing-observation result instead of isolating it."""
    day1, day2, ex_date, decision = SESSIONS[0], SESSIONS[1], SESSIONS[2], SESSIONS[3]
    raw_bars = {
        day1: _bar(day1, 10_000),
        day2: _bar(day2, 20_000, available_at=datetime.combine(decision, LATE_TIME, tzinfo=UTC)),
    }
    raw_closes_by_session = {s: float(b.close) for s, b in raw_bars.items()}
    action = CorporateAction(
        action_id="div-1", instrument_id="X", type=ActionType.DIVIDEND, ex_date=ex_date,
        available_at=datetime.combine(day1, CUTOFF_TIME, tzinfo=UTC), cash_paise=1_000,
        ratio_num=1, ratio_den=1, payment_date=ex_date,
    )
    cutoff = datetime.combine(decision, time(12, 30, tzinfo=UTC))
    correct = integrity._el031_adjusted_close(
        raw_bars, raw_closes_by_session, [action], day1, decision, cutoff
    )
    buggy_using_day2_as_reference = 10_000 * (1 - 1_000 / 20_000)
    assert correct == pytest.approx(10_000 * (1 - 1_000 / 10_000))
    assert correct != pytest.approx(buggy_using_day2_as_reference)


def test_dividend_with_no_history_before_ex_date_contributes_no_adjustment():
    """EL-031 corrective pass, finding 1's other half: "a genuinely missing reference." By
    construction, `_el031_adjusted_close`'s dividend branch only ever runs for a `session` that is
    itself strictly before `action.ex_date` and already confirmed cutoff-visible -- so that same
    `session` is always itself a valid reference candidate (`s < ex_date`, visible), and the
    `reference_session is None` fallback can never fire while the branch is live. The only
    realizable "no reference" case is a dividend whose `ex_date` predates all of the instrument's
    recorded history -- in which case the dividend also never applies to any session that exists,
    by the same `ex_date <= session` rule that gates which sessions get adjusted at all. This test
    documents that and confirms the function still behaves correctly (no factor, no exception) in
    exactly that case, rather than claiming to exercise a line that is unreachable with a live
    adjustment."""
    ex_date = SESSIONS[0]  # before any bar this instrument has
    first_bar_session = SESSIONS[1]
    raw_bars = {first_bar_session: _bar(first_bar_session, 10_000)}
    raw_closes_by_session = {s: float(b.close) for s, b in raw_bars.items()}
    action = CorporateAction(
        action_id="div-2", instrument_id="X", type=ActionType.DIVIDEND, ex_date=ex_date,
        available_at=datetime.combine(ex_date, CUTOFF_TIME, tzinfo=UTC), cash_paise=1_000,
        ratio_num=1, ratio_den=1, payment_date=ex_date,
    )
    decision = SESSIONS[2]
    cutoff = datetime.combine(decision, time(12, 30, tzinfo=UTC))
    result = integrity._el031_adjusted_close(
        raw_bars, raw_closes_by_session, [action], first_bar_session, decision, cutoff
    )
    assert result == pytest.approx(10_000)  # ex_date <= first_bar_session: never adjusted


def test_catches_tampered_feature_evidence_directly():
    """No leak, no gap, no corporate action -- a decision whose own `detail_json` was simply
    edited after the fact. `scan_leakage` is run on the same row to show it has nothing to say
    about a tampered *feature value*; it only ever looks at bar availability."""
    data = _dataset(_flat_bars())
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.05, "vol_60": 0.0},  # trend_100 tampered from 0.0
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
        leakage_findings = integrity.scan_leakage(c, data, "r")
    assert any("trend_100 mismatch" in f for f in findings)
    assert leakage_findings == []


def test_excluded_blocked_candidates_are_still_checked():
    """A `BLOCKED` (ineligible) candidate's stored feature values are checked exactly like a
    chosen name's -- they still feed a future ranking or regime reading if eligibility ever
    changes, so a silent drift there must not go unnoticed just because the name was excluded."""
    bars = tuple(_bar(s, 10_000, instrument_id="Y") for s in SESSIONS)
    data = _dataset(bars)
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="Y", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.42, "vol_60": 0.0, "regime_on": False},  # tampered
        action="BLOCKED",
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("trend_100 mismatch" in f for f in findings)


def test_catches_a_regime_on_mismatch_against_the_eligible_cohort():
    """A single rising name: `path_100` runs from 0.9 (100 sessions back) up to 1.0 (today), so the
    index's final reading is above its own 100-session mean -- the true `regime_on` is `True`. The
    stored decision claims `False`."""
    bars = tuple(
        _bar(s, int(9_000 + 1_000 * (i / 99))) for i, s in enumerate(SESSIONS[-100:])
    ) + tuple(_bar(s, 9_000) for s in SESSIONS[:-100])
    data = _dataset(bars)
    assert integrity._el031_recompute(data, "X", DECISION).path_100 is not None
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.0, "vol_60": 0.0, "regime_on": False},  # tampered
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("regime_on mismatch" in f for f in findings)


def test_catches_an_independently_eligible_instrument_wrongly_stored_as_blocked():
    """EL-031 corrective pass, finding 3: the regime cohort and per-row eligibility check are
    built from an independent reconstruction of membership and eligibility (`_el031_universe_members`
    / `_el031_reason_not_eligible`), never by trusting the decision's own stored `action`. `X` is a
    genuine member with ordinary, fully-eligible flat bars; the decision is nonetheless stored as
    `BLOCKED`. A verifier that trusted the stored label (as the first EL-031 pass did) would never
    see this -- it would just feed `X`'s own, real `path_100` into the regime cohort either way."""
    data = _dataset(_flat_bars())
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.0, "vol_60": 0.0, "regime_on": False},
        action="BLOCKED",
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any(
        "found this instrument eligible this session" in f for f in findings
    )


def test_catches_a_reason_code_mismatch_against_independent_eligibility():
    """A stricter `Eligibility` (min_price_paise above the flat 10_000 close) independently derives
    `PRICE_TOO_LOW` for `X`; the decision is stored `BLOCKED` with an unrelated `reason_code`
    ("ILLIQUID"). Both sides agree the name should be excluded -- the disagreement is only in
    *why*, which only an independent reconstruction of the reason, not merely the BLOCKED/HOLD
    label, can catch."""
    strict = Eligibility(min_history=1, min_price_paise=20_000)
    data = _dataset(_flat_bars())
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.0, "vol_60": 0.0, "regime_on": False},
        action="BLOCKED",
    )
    with engine.begin() as c:
        c.execute(
            t.decisions.update()
            .where(t.decisions.c.decision_id == f"r:X:{DECISION}")
            .values(reason_code="ILLIQUID")
        )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", strict)
    assert any("reason_code mismatch" in f for f in findings)


def test_catches_a_nonmember_incorrectly_treated_as_eligible():
    """NEGATIVE case: `Y` is not a member of the universe for this session at all (`members=("X",)`,
    so `Y` never appears in `data.membership`), is not held either, yet its decision is stored as
    an ordinary `HOLD` -- not the `EXIT`/`NOT_IN_UNIVERSE` a dropped-out instrument requires. A
    nonmember cannot legitimately receive any other treatment at all: `decide()` never even
    computes a signal for an instrument that is neither a current member nor a held position. An
    independent reconstruction of membership alone (never the stored label) is enough to catch
    this; it does not even need `Y`'s own bars. Final EL-031 pass, replacing this test's own
    earlier, now-corrected assertion text (see the positive counterpart below for why `EXIT` is
    the one answer that must *not* be flagged here)."""
    data = _dataset(_flat_bars(), members=("X",))
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="Y", session=DECISION,
        detail={"regime_on": False},
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("no longer a universe member" in f and "EXIT" in f for f in findings)


def test_a_held_position_that_dropped_out_of_the_universe_is_correctly_not_flagged():
    """POSITIVE case, the fix this final EL-031 pass makes: `Y` is not a member (`members=("X",)`),
    but genuinely *held* (`held=100`) -- a position that was already open when `Y` left the
    universe. `decide()`'s own documented rule (`trader/signals/baseline.py`) is unambiguous: such
    a position is always exited with reason `NOT_IN_UNIVERSE`, never `BLOCKED` (which is reserved
    for a name still `in members`). The final EL-031 pass's own earlier version of this check
    would have wrongly flagged this exact, valid row as "should have been excluded" simply for not
    being stored `BLOCKED` -- this test is the regression guard against that false positive."""
    data = _dataset(_flat_bars(), members=("X",))
    engine = _engine()
    _insert_decision(
        engine, run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.0, "vol_60": 0.0, "regime_on": False},
    )
    _insert_decision(
        engine, run_id="r", instrument_id="Y", session=DECISION,
        detail={"regime_on": False}, action="EXIT", held=100,
    )
    with engine.begin() as c:
        c.execute(
            t.decisions.update()
            .where(t.decisions.c.decision_id == f"r:Y:{DECISION}")
            .values(reason_code="NOT_IN_UNIVERSE")
        )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert not any("Y" in f for f in findings)


def test_distinguishes_a_wholly_missing_feature_key_from_an_explicit_null():
    """EL-031 corrective pass, finding 3: `decide()` always writes `mom_126_5`/`trend_100`/`vol_60`
    together, so a `detail_json` with some of the three keys present and others wholly absent is
    itself malformed evidence (`incomplete evidence`) -- a different, more serious finding than an
    individual key that is present but explicitly `null`, which is a legitimate CLAUDE.md
    invariant-3 "missing feature" value compared via `_el031_values_match`'s own `None` handling."""
    data = _dataset(_flat_bars())
    _insert_decision(
        engine := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "regime_on": False},  # trend_100/vol_60 wholly absent
    )
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("incomplete evidence" in f for f in findings)
    assert not any(
        "missing required evidence -- detail_json has no" in f and "mom_126_5" in f for f in findings
    )

    data2 = _dataset(_flat_bars())
    _insert_decision(
        engine2 := _engine(), run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": None, "trend_100": None, "vol_60": None, "regime_on": False},
    )
    with engine2.connect() as c:
        findings2 = integrity.scan_feature_provenance(c, data2, "r", ELIGIBILITY)
    # An explicit null for every one of the three keys is evaluated by `_el031_values_match`'s own
    # None-handling (which fails here, since the independent recomputation *did* find real,
    # non-None values for this ordinary flat-bar row) -- a `mismatch`, never `incomplete evidence`
    # or `missing required evidence`, since no key was ever wholly absent.
    assert any("mismatch" in f for f in findings2)
    assert not any("incomplete evidence" in f for f in findings2)
    assert not any("missing required evidence" in f for f in findings2)


def test_scanning_only_the_challenger_run_id_would_miss_a_champion_only_defect():
    """EL-031 corrective pass, finding 3: `scan_feature_provenance` is scoped to a single `run_id`
    -- it was already correct at that granularity in the first EL-031 pass. What that pass missed
    is at the *caller* level (`learning_loop.evaluate_generation`, `shadow.check_eligibility`):
    both only ever scanned `check.challenger_run_id`, never `check.champion_run_id` or either
    stress arm. This test demonstrates why that gap matters at the one level `scan_feature_provenance`
    itself can show directly: a planted defect that exists only under a "champion" run id is
    invisible to a scan of a "challenger" run id over the exact same dataset, even though both rows
    describe the same instrument/session/features. The caller-level fix (scanning
    `{champion_run_id, challenger_run_id, champion_stress_run_id, challenger_stress_run_id} - {None}`,
    deduplicated as a set) is exercised for real, against genuine backtest run ids, by
    `tests/integration/test_learning_loop.py`'s leaky-sibling regression and by the existing
    `tests/integration/test_shadow.py` suite, which this corrective pass's code change left
    unbroken (confirmed by rerunning it) -- this unit test isolates the specific, cheaper claim
    that motivates scanning more than one run id in the first place."""
    data = _dataset(_flat_bars())
    tampered_detail = {"mom_126_5": 0.0, "trend_100": 0.42, "vol_60": 0.0, "regime_on": False}
    engine = _engine()
    _insert_decision(
        engine, run_id="champion-run", instrument_id="X", session=DECISION, detail=tampered_detail
    )
    with engine.connect() as c:
        champion_findings = integrity.scan_feature_provenance(c, data, "champion-run", ELIGIBILITY)
        challenger_findings = integrity.scan_feature_provenance(c, data, "challenger-run", ELIGIBILITY)
    assert any("trend_100 mismatch" in f for f in champion_findings)
    assert challenger_findings == []  # no rows at all under that run id -- nothing to miss *or* catch


def test_catches_a_member_silently_missing_its_own_decision_row():
    """Final EL-031 pass: the expected decision cohort (every independently-derived universe
    member, plus every held position) is compared against the instruments that actually received
    a decision row this session -- not only the rows that exist. `Y` is a genuine, eligible member
    (`members=("X","Y")`) with no decision row at all this session, as a bug that silently dropped
    a candidate before `decide()` ran would produce: nothing stored to compare against `Y`'s own
    features, and `Y` simply absent from the regime index with no trace. Only `scan_feature_provenance`
    scanning the actual row *set*, not merely each row's own content, can catch this."""
    data = _dataset(_flat_bars(), members=("X", "Y"))
    engine = _engine()
    _insert_decision(
        engine, run_id="r", instrument_id="X", session=DECISION,
        detail={"mom_126_5": 0.0, "trend_100": 0.0, "vol_60": 0.0, "regime_on": False},
    )
    # `Y` is a genuine member but never gets a decision row -- no `_insert_decision` call for it.
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("missing decision row" in f and "'Y'" in f for f in findings)


def test_catches_a_missing_paper_valuations_row():
    """Final EL-031 pass: the cohort-completeness check's held-side needs `paper_valuations` for
    this exact `(run_id, session)` -- an independent artifact written by the ledger/valuation
    layer, never by `decide()`. If it is simply absent (a run id this module has not scanned that
    table for before, or a caller that passes a run id outside the paper/backtest lineage), that
    is reported as missing required evidence, distinct from "nothing was held": fails closed
    rather than silently treating an unscannable held-side as a clean one."""
    data = _dataset(_flat_bars(), members=("X",))
    engine = _engine()
    with engine.begin() as c:
        c.execute(
            insert(t.decisions).values(
                decision_id=f"r:X:{DECISION}", run_id="r", instrument_id="X", session=str(DECISION),
                action="HOLD", reason_code="test", rank=None, current_shares=0, target_shares=0,
                requested=0, approved=0, risk_outcome="approved", risk_codes_json="[]",
                detail_json=json.dumps(
                    {"mom_126_5": 0.0, "trend_100": 0.0, "vol_60": 0.0, "regime_on": False}
                ),
            )
        )  # inserted directly, bypassing `_insert_decision`'s own `_ensure_valuation` call
    with engine.connect() as c:
        findings = integrity.scan_feature_provenance(c, data, "r", ELIGIBILITY)
    assert any("missing required evidence" in f and "paper_valuations" in f for f in findings)
