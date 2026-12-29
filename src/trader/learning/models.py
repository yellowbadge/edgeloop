"""Forecasting engine: no-skill and rule-based references, Ridge, LightGBM quantile (M3-02).

Deterministic by construction: every estimator here takes an explicit `seed` and nothing reads
global random state. No deep learning, no reinforcement learning, no runtime LLM call — this is
strictly point-in-time, tabular, closed-form or gradient-boosted regression over the features in
`trader.features.build.Features`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from sklearn.linear_model import Ridge

from trader.features.build import Features

QUANTILES = (0.1, 0.5, 0.9)


class Predictor(Protocol):
    """What `LightGBMQuantileForecaster` needs from a per-quantile model: either an `LGBMRegressor`
    or a registry-restored `Booster` wrapper (`trader.registry._BoosterPredictor`)."""

    def predict(self, x: np.ndarray) -> np.ndarray: ...


# The feature manifest: the exact, ordered set of columns every model here is fit and scored on.
# Anything that touches it is a different feature manifest and must be hashed and versioned as one
# (see learning.registry). NaN-valued features (a blanked window, EL-016) are imputed to 0.0 by
# `to_vector`, which is itself a training-only decision: fit nothing else on the missing pattern.
FEATURE_MANIFEST: tuple[str, ...] = (
    "mom_126_5",
    "ret_5",
    "ret_20",
    "trend_100",
    "vol_60",
    "dd_126",
    "adv_ratio",
    "max_abs_move_5",
)


def to_vector(features: Features) -> list[float]:
    return [_safe(getattr(features, name)) for name in FEATURE_MANIFEST]


def _safe(value: float) -> float:
    return 0.0 if math.isnan(value) else value


def no_skill(rows: Sequence[Features]) -> list[float]:
    """Predicts zero excess return for everything: the floor every other forecast must clear."""
    return [0.0 for _ in rows]


def rule_based(rows: Sequence[Features]) -> list[float]:
    """A fixed, untrained heuristic: last quarter's momentum, clipped. Not fit on any split, so it
    needs no train/tune/test distinction — only a comparison point for the fitted models below."""
    return [max(-0.25, min(0.25, _safe(r.mom_126_5))) for r in rows]


@dataclass
class RidgeForecaster:
    """A point (q50-only) linear baseline. `alpha` is the standard ridge penalty."""

    alpha: float = 1.0
    seed: int = 0
    _model: Ridge | None = None

    def fit(self, rows: Sequence[Features], labels: Sequence[float]) -> RidgeForecaster:
        x = np.array([to_vector(r) for r in rows])
        self._model = Ridge(alpha=self.alpha, random_state=self.seed).fit(x, np.array(labels))
        return self

    def predict(self, rows: Sequence[Features]) -> list[float]:
        if self._model is None:
            raise RuntimeError("fit() must be called before predict()")
        x = np.array([to_vector(r) for r in rows])
        return [float(v) for v in self._model.predict(x)]


@dataclass
class QuantileForecast:
    q10: list[float]
    q50: list[float]
    q90: list[float]

    def __post_init__(self) -> None:
        if not len(self.q10) == len(self.q50) == len(self.q90):
            raise ValueError("quantile predictions must have matching length")


def enforce_quantile_order(forecast: QuantileForecast) -> QuantileForecast:
    """LightGBM fits each quantile independently, so q10 > q50 (or q50 > q90) can happen on a
    noisy row. The correction is the standard one: sort each row's three predictions, which can
    only narrow a crossing, never invent new separation between them."""
    stacked = np.sort(np.stack([forecast.q10, forecast.q50, forecast.q90], axis=1), axis=1)
    return QuantileForecast(q10=list(stacked[:, 0]), q50=list(stacked[:, 1]), q90=list(stacked[:, 2]))


@dataclass
class LightGBMQuantileForecaster:
    """Three independent `LGBMRegressor(objective="quantile")` models, one per quantile in
    `QUANTILES`, with deterministic seeding and crossing-quantile correction applied at predict
    time (never at fit time, so each quantile model's own fit stays inspectable on its own)."""

    seed: int = 0
    n_estimators: int = 100
    max_depth: int = 3
    learning_rate: float = 0.05
    _models: dict[float, Predictor] | None = None

    def fit(self, rows: Sequence[Features], labels: Sequence[float]) -> LightGBMQuantileForecaster:
        from lightgbm import LGBMRegressor

        x = np.array([to_vector(r) for r in rows])
        y = np.array(labels)
        self._models = {
            q: LGBMRegressor(
                objective="quantile",
                alpha=q,
                n_estimators=self.n_estimators,
                max_depth=self.max_depth,
                learning_rate=self.learning_rate,
                random_state=self.seed,
                verbosity=-1,
                min_child_samples=5,
            ).fit(x, y)
            for q in QUANTILES
        }
        return self

    def predict(self, rows: Sequence[Features]) -> QuantileForecast:
        if self._models is None:
            raise RuntimeError("fit() must be called before predict()")
        x = np.array([to_vector(r) for r in rows])
        raw = {q: [float(v) for v in model.predict(x)] for q, model in self._models.items()}
        return enforce_quantile_order(QuantileForecast(q10=raw[0.1], q50=raw[0.5], q90=raw[0.9]))
