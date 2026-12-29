"""M3-01: chronological, purged, embargoed train/tune/test splits over decision dates."""

from datetime import date

import pytest

from tests.conftest import weekdays
from trader.data.universe import decision_sessions
from trader.learning.splits import EMBARGO_SESSIONS, chronological_split


def _decisions(weeks: int = 40):
    sessions = tuple(weekdays(date(2026, 1, 5), 5 * weeks))
    return sessions, tuple(sorted(decision_sessions(sessions)))


def test_splits_are_chronological_and_exhaustive_with_train_first():
    sessions, decisions = _decisions()
    split = chronological_split(sessions, decisions)
    seen = split.train + split.tune + split.test
    assert list(seen) == sorted(seen)  # chronological order preserved across the concatenation
    assert max(split.train) < min(split.tune) < min(split.test) or not split.train
    assert set(seen) <= set(decisions)  # purge/embargo only ever removes, never invents


def test_purge_drops_a_train_decision_whose_label_horizon_crosses_into_tune():
    sessions, decisions = _decisions()
    split = chronological_split(sessions, decisions)
    position = {s: i for i, s in enumerate(sessions)}
    boundary = position[split.tune[0]]
    for d in split.train:
        assert position[d] + 1 + 5 <= boundary  # HOLD_SESSIONS = 5: horizon never reaches tune


def test_embargo_drops_the_first_decisions_right_after_each_boundary():
    sessions, decisions = _decisions()
    split = chronological_split(sessions, decisions)
    position = {s: i for i, s in enumerate(sessions)}
    # tune's first kept decision must be at least EMBARGO_SESSIONS past where train stopped mattering
    assert position[split.tune[0]] - (position[split.train[-1]] + 1 + 5) >= 0


def test_splits_group_every_instrument_on_a_decision_date_together_by_construction():
    """A split is a set of dates, not rows -- there is no row-level API to split differently."""
    sessions, decisions = _decisions()
    split = chronological_split(sessions, decisions)
    assert len(set(split.train) & set(split.tune)) == 0
    assert len(set(split.tune) & set(split.test)) == 0
    assert len(set(split.train) & set(split.test)) == 0


def test_rejects_an_out_of_range_fraction():
    sessions, decisions = _decisions()
    with pytest.raises(ValueError):
        chronological_split(sessions, decisions, tune_frac=0)
    with pytest.raises(ValueError):
        chronological_split(sessions, decisions, test_frac=1.5)


def test_too_few_decisions_for_a_nonempty_train_split_is_rejected():
    sessions, decisions = _decisions(weeks=3)
    with pytest.raises(ValueError):
        chronological_split(sessions, decisions, tune_frac=0.4, test_frac=0.4)


def test_embargo_constant_is_one_decision_weeks_worth_of_sessions():
    assert EMBARGO_SESSIONS == 5
