"""Chronological train/tune/test splits over decision dates, purged and embargoed (M3-01).

A split is a set of *decision dates*, never of individual rows: every instrument decided on the
same date lands in the same split, so a row never crosses the boundary its own decision date did
not cross. Preprocessing (scalers, imputers, anything with a `fit`) must be fit on `train` only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from trader.learning.labels import HOLD_SESSIONS

EMBARGO_SESSIONS = 5  # one decision-week's worth of trading sessions


@dataclass(frozen=True)
class Split:
    train: tuple[date, ...]
    tune: tuple[date, ...]
    test: tuple[date, ...]


def _horizon_end_index(position: dict[date, int], decision: date) -> int:
    return position[decision] + 1 + HOLD_SESSIONS  # the session index this decision's label needs


def chronological_split(
    sessions: tuple[date, ...],
    decisions: tuple[date, ...],
    tune_frac: float = 0.15,
    test_frac: float = 0.15,
) -> Split:
    """Decisions sorted chronologically, cut by count into train/tune/test, then purged (drop a
    decision whose label horizon reaches into the next split) and embargoed (also drop the
    `EMBARGO_SESSIONS` sessions' worth of decisions right after each boundary, so a feature's own
    lookback window in the later split cannot lean on anything right at the cut)."""
    if not 0 < tune_frac < 1 or not 0 < test_frac < 1:
        raise ValueError("tune_frac and test_frac must be between 0 and 1")
    ordered = sorted(decisions)
    n = len(ordered)
    n_test = max(1, int(n * test_frac))
    n_tune = max(1, int(n * tune_frac))
    n_train = n - n_tune - n_test
    if n_train < 1:
        raise ValueError("not enough decisions for a non-empty train split")
    train, tune, test = ordered[:n_train], ordered[n_train : n_train + n_tune], ordered[n_train + n_tune :]

    position = {s: i for i, s in enumerate(sessions)}

    def purge_and_embargo(earlier: list[date], later: list[date]) -> tuple[list[date], list[date]]:
        if not earlier or not later:
            return earlier, later
        boundary = position[later[0]]
        kept_earlier = [d for d in earlier if _horizon_end_index(position, d) <= boundary]
        kept_later = [d for d in later if position[d] - boundary >= EMBARGO_SESSIONS]
        return kept_earlier, kept_later

    train, tune = purge_and_embargo(train, tune)
    tune, test = purge_and_embargo(tune, test)
    return Split(train=tuple(train), tune=tuple(tune), test=tuple(test))
