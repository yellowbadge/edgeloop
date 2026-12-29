"""Forecast calibration and diagnostics (M3-03). Reports forecast quality only -- never a
simulated trading return, which belongs to `trader.paper` and `trader.validation` instead."""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Diagnostics:
    n: int
    failures: int  # rows that could not be scored (e.g. a NaN label) -- counted, never silently dropped
    rank_ic: float | None  # Spearman correlation of the point forecast against the label
    pinball_loss: float | None  # mean pinball loss at q50; the model's primary scoring rule
    coverage: float | None  # fraction of labels inside [q10, q90]
    interval_width: float | None  # mean q90 - q10
    bias: float | None  # mean(prediction - label) at q50


def _rank(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        average_rank = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = average_rank
        i = j + 1
    return ranks


def rank_ic(predictions: list[float], labels: list[float]) -> float | None:
    """Spearman rank correlation. `None`, not 0.0, when there is nothing to rank (fewer than two
    distinct predictions or labels) -- a flat input is a failure to report, not a zero signal."""
    if len(predictions) < 2 or len(set(predictions)) < 2 or len(set(labels)) < 2:
        return None
    rp, rl = _rank(predictions), _rank(labels)
    return statistics.correlation(rp, rl)


def pinball_loss(predictions: list[float], labels: list[float], quantile: float) -> float:
    losses = [
        (label - pred) * quantile if label >= pred else (pred - label) * (1 - quantile)
        for pred, label in zip(predictions, labels, strict=True)
    ]
    return statistics.fmean(losses)


def coverage(lower: list[float], upper: list[float], labels: list[float]) -> float:
    hits = sum(lo <= y <= hi for lo, hi, y in zip(lower, upper, labels, strict=True))
    return hits / len(labels)


def interval_width(lower: list[float], upper: list[float]) -> float:
    return statistics.fmean(hi - lo for lo, hi in zip(lower, upper, strict=True))


def bias(predictions: list[float], labels: list[float]) -> float:
    return statistics.fmean(p - y for p, y in zip(predictions, labels, strict=True))


def evaluate(q10: list[float], q50: list[float], q90: list[float], labels: list[float]) -> Diagnostics:
    """One call site for every metric above, with failures counted rather than raising."""
    n = len(labels)
    failures = sum(not (v == v) for v in labels)  # NaN labels, if any slip through upstream
    clean = [i for i in range(n) if labels[i] == labels[i]]
    if not clean:
        return Diagnostics(
            n=n,
            failures=failures,
            rank_ic=None,
            pinball_loss=None,
            coverage=None,
            interval_width=None,
            bias=None,
        )
    cq10, cq50, cq90, clabels = ([x[i] for i in clean] for x in (q10, q50, q90, labels))
    return Diagnostics(
        n=n,
        failures=failures,
        rank_ic=rank_ic(cq50, clabels),
        pinball_loss=pinball_loss(cq50, clabels, 0.5),
        coverage=coverage(cq10, cq90, clabels),
        interval_width=interval_width(cq10, cq90),
        bias=bias(cq50, clabels),
    )


Regime = Literal["calm", "volatile", "trending", "reverting"]


def by_regime(values: list[float], regimes: list[Regime]) -> dict[Regime, list[float]]:
    out: dict[Regime, list[float]] = {}
    for value, regime in zip(values, regimes, strict=True):
        out.setdefault(regime, []).append(value)
    return out
