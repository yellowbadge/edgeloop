"""Paired circular block bootstrap. The seed is mandatory so a reported interval can be reproduced."""

from __future__ import annotations

import random
from collections.abc import Sequence


def lower_bound(
    differences: Sequence[float],
    *,
    seed: int,
    block_length: int = 5,
    resamples: int = 10_000,
    confidence: float = 0.95,
) -> float:
    """One-sided lower confidence bound on the mean of paired differences."""
    n = len(differences)
    if block_length < 1 or n < block_length:
        raise ValueError("need at least one full block of observations")
    if not 0.5 < confidence < 1 or resamples < 100:
        raise ValueError("confidence must be in (0.5, 1) and resamples >= 100")
    rng = random.Random(seed)
    doubled = list(differences) + list(differences)
    means = []
    for _ in range(resamples):
        sample: list[float] = []
        while len(sample) < n:
            start = rng.randrange(n)
            sample.extend(doubled[start : start + block_length])
        means.append(sum(sample[:n]) / n)
    means.sort()
    return means[int((1 - confidence) * resamples)]
