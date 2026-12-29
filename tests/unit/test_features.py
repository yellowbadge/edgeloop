"""EL-016: a lookback must be aligned to the real session calendar, not to however many observations
happen to be visible. A gap inside a window must make that feature missing, never silently computed
over a shifted or shorter span."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, time

from tests.conftest import weekdays
from trader.data.universe import MarketIndex
from trader.domain import Bar, DataKind, Dataset, Instrument, MembershipEvent
from trader.features.build import compute

SESSIONS = weekdays(date(2026, 1, 5), 140)
DECISION = SESSIONS[-1]


def _bar(iid: str, session: date, price: int = 10_000) -> Bar:
    return Bar(
        instrument_id=iid,
        session=session,
        available_at=datetime.combine(session, time(10, 30, tzinfo=UTC)),
        open=price,
        high=price,
        low=price,
        close=price,
        volume=1_000_000,
    )


def _market(skip: date | None) -> MarketIndex:
    """Two identical flat-price instruments, 140 sessions, 10,000 paise: FULL has every bar, GAP is
    missing the one at `skip` (if given)."""
    bars = [_bar("FULL", s) for s in SESSIONS]
    bars += [_bar("GAP", s) for s in SESSIONS if s != skip]
    data = Dataset(
        kind=DataKind.SYNTHETIC,
        provider_id="synthetic",
        sessions=tuple(SESSIONS),
        instruments=(
            Instrument(id="FULL", symbol="FULL", active_from=SESSIONS[0]),
            Instrument(id="GAP", symbol="GAP", active_from=SESSIONS[0]),
        ),
        bars=tuple(bars),
        actions=(),
        membership=tuple(
            MembershipEvent(
                instrument_id=i,
                change="add",
                effective_date=SESSIONS[0],
                available_at=datetime.combine(SESSIONS[0], time(10, 30, tzinfo=UTC)),
            )
            for i in ("FULL", "GAP")
        ),
    )
    return MarketIndex(data)


def test_a_flat_full_history_gives_clean_zero_valued_windowed_features():
    market = _market(skip=None)
    full = compute(market, "FULL", DECISION)
    assert full is not None
    assert full.missing_recent == 0
    assert (full.vol_60, full.trend_100, full.dd_126, full.mom_126_5) == (0.0, 0.0, 0.0, 0.0)
    assert len(full.path_100) == 100 and all(p == 1.0 for p in full.path_100)


def test_a_deep_gap_outside_the_recent_window_still_blanks_every_window_spanning_it():
    """A gap 50 sessions back is far outside `missing_recent`'s last-5-session check and outside the
    20-session ADV window, so those stay clean — but it falls inside the 60/100/126-session windows,
    which must come out missing rather than quietly computed over 139, not 140, calendar sessions."""
    skip = SESSIONS[-50]
    market = _market(skip=skip)
    gapped = compute(market, "GAP", DECISION)
    assert gapped is not None
    assert gapped.missing_recent == 0  # the gap is not among the last 5 sessions
    assert math.isnan(gapped.vol_60)
    assert math.isnan(gapped.trend_100)
    assert math.isnan(gapped.dd_126)
    assert gapped.path_100 == ()
    # Unaffected: these windows (5, 20 sessions) never reach back to session -50.
    assert not math.isnan(gapped.ret_5)
    assert not math.isnan(gapped.ret_20)
    assert not math.isnan(gapped.adv_ratio)
    assert gapped.adv20_paise > 0
    # mom_126_5 reads single points at -5 and -126, neither of which is the skipped session.
    assert not math.isnan(gapped.mom_126_5)


def test_a_gap_in_the_last_five_sessions_is_counted_and_still_blanks_the_shorter_windows():
    """`-3` falls inside the 5- and 20-session traded-value windows (so adv20/adv_ratio go missing
    too), but not at the single points `at(5)` or `at(20)` read for `ret_5`/`ret_20`, which stay clean."""
    skip = SESSIONS[-3]
    market = _market(skip=skip)
    gapped = compute(market, "GAP", DECISION)
    assert gapped is not None
    assert gapped.missing_recent == 1
    assert math.isnan(gapped.vol_60)
    assert gapped.adv20_paise == 0
    assert math.isnan(gapped.adv_ratio)
    assert not math.isnan(gapped.ret_5)
    assert not math.isnan(gapped.ret_20)


def test_history_counts_every_visible_bar_gap_or_not():
    market = _market(skip=SESSIONS[-50])
    full = compute(market, "FULL", DECISION)
    gapped = compute(market, "GAP", DECISION)
    assert full is not None and gapped is not None
    assert full.history == 140 and gapped.history == 139
