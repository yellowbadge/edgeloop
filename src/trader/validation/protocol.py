"""Pre-registered evaluation arithmetic: what counts as one observation, and multiple-testing control."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from datetime import date

# Decision at t, entry at the open of t+1, label closes at the open of t+6.
LABEL_END_SESSIONS = 6


def matured_decision_dates(
    calendar: Sequence[date], decisions: set[date], first: date, last: date
) -> list[date]:
    """Weekly decision dates in [first, last] whose label completes by `last`.

    One date is one observation, however many stocks were scored on it.
    """
    position = {s: i for i, s in enumerate(calendar)}
    end = max((i for i, s in enumerate(calendar) if s <= last), default=-1)
    return sorted(d for d in decisions if d >= first and position[d] + LABEL_END_SESSIONS <= end)


def required_history_sessions(
    *,
    warmup: int = 252,
    initial_train: int = 504,
    purge: int = LABEL_END_SESSIONS,
    embargo: int = 5,
    oos_years: float = 3,
    sessions_per_year: int = 248,
) -> int:
    """Sessions needed before the first expanding walk-forward result is possible."""
    return warmup + initial_train + purge + embargo + math.ceil(oos_years * sessions_per_year)


def p_value(
    differences: Sequence[float], *, seed: int, block_length: int = 5, resamples: int = 10_000
) -> float:
    """One-sided p-value for mean(differences) > 0, resampling blocks from the centred series."""
    n = len(differences)
    if block_length < 1 or n < block_length or resamples < 100:
        raise ValueError("need at least one full block and 100 resamples")
    observed = sum(differences) / n
    centred = [d - observed for d in differences] * 2
    rng = random.Random(seed)
    extreme = 0
    for _ in range(resamples):
        sample: list[float] = []
        while len(sample) < n:
            start = rng.randrange(n)
            sample.extend(centred[start : start + block_length])
        extreme += sum(sample[:n]) / n >= observed
    return (extreme + 1) / (resamples + 1)


def holm_rejections(p_values: Mapping[str, float], *, family_size: int, alpha: float = 0.05) -> set[str]:
    """Holm step-down. `family_size` counts every declared trial, including failed and abandoned ones."""
    if family_size < len(p_values) or not 0 < alpha < 1:
        raise ValueError("family_size must cover every trial and alpha must be in (0, 1)")
    rejected: set[str] = set()
    for step, (name, p) in enumerate(sorted(p_values.items(), key=lambda item: (item[1], item[0]))):
        if p > alpha / (family_size - step):
            break
        rejected.add(name)
    return rejected
