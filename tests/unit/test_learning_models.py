"""M3-02: reference forecasts, Ridge, and LightGBM quantile regression with crossing correction."""

import math
import random

from trader.features.build import Features
from trader.learning.models import (
    LightGBMQuantileForecaster,
    QuantileForecast,
    RidgeForecaster,
    enforce_quantile_order,
    no_skill,
    rule_based,
    to_vector,
)


def _row(mom: float = 0.0) -> Features:
    return Features(
        history=140,
        missing_recent=0,
        last_close_paise=10_000,
        adv20_paise=1_000_000,
        mom_126_5=mom,
        ret_5=0.0,
        ret_20=0.0,
        trend_100=0.0,
        vol_60=0.1,
        dd_126=0.0,
        adv_ratio=1.0,
        max_abs_move_5=0.02,
        path_100=(),
    )


def test_no_skill_predicts_zero_for_every_row():
    assert no_skill([_row(), _row(mom=0.5)]) == [0.0, 0.0]


def test_rule_based_tracks_momentum_but_is_clipped():
    assert rule_based([_row(mom=0.1)])[0] == 0.1
    assert rule_based([_row(mom=5.0)])[0] == 0.25  # clipped, never unbounded
    assert rule_based([_row(mom=-5.0)])[0] == -0.25


def test_to_vector_imputes_nan_features_to_zero():
    row = _row()
    row = Features(**{**row.__dict__, "trend_100": math.nan})
    vector = to_vector(row)
    assert all(v == v for v in vector)  # no NaN reaches a model


def test_ridge_fits_a_linear_signal_better_than_no_skill():
    random.seed(0)
    rows = [_row(mom=m) for m in [i / 50 - 1 for i in range(100)]]
    labels = [0.3 * r.mom_126_5 + random.gauss(0, 0.001) for r in rows]
    model = RidgeForecaster(alpha=0.1, seed=0).fit(rows, labels)
    predictions = model.predict(rows)
    ridge_error = sum((p - y) ** 2 for p, y in zip(predictions, labels, strict=True))
    no_skill_error = sum(y**2 for y in labels)
    assert ridge_error < no_skill_error


def test_enforce_quantile_order_sorts_a_crossing_row_without_changing_well_ordered_ones():
    forecast = QuantileForecast(q10=[0.05, -0.1], q50=[0.0, 0.0], q90=[-0.02, 0.1])
    fixed = enforce_quantile_order(forecast)
    for q10, q50, q90 in zip(fixed.q10, fixed.q50, fixed.q90, strict=True):
        assert q10 <= q50 <= q90
    # the already-ordered second row is untouched
    assert (fixed.q10[1], fixed.q50[1], fixed.q90[1]) == (-0.1, 0.0, 0.1)


def test_lightgbm_quantile_forecaster_is_deterministic_and_ordered():
    random.seed(1)
    rows = [_row(mom=m) for m in [i / 50 - 1 for i in range(120)]]
    labels = [0.2 * r.mom_126_5 + random.gauss(0, 0.01) for r in rows]
    a = LightGBMQuantileForecaster(seed=7).fit(rows, labels).predict(rows)
    b = LightGBMQuantileForecaster(seed=7).fit(rows, labels).predict(rows)
    assert a.q10 == b.q10 and a.q50 == b.q50 and a.q90 == b.q90  # same seed, same data, same output
    assert all(lo <= mid <= hi for lo, mid, hi in zip(a.q10, a.q50, a.q90, strict=True))
