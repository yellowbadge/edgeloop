"""M3-03: calibration metrics, and synthetic scenarios proving the engine finds signal where it
is deliberately present and does not manufacture it where it is deliberately absent."""

import math
import random

from trader.learning.calibration import (
    bias,
    by_regime,
    coverage,
    evaluate,
    interval_width,
    pinball_loss,
    rank_ic,
)


def test_rank_ic_is_perfect_for_a_monotone_relationship():
    predictions = [1.0, 2.0, 3.0, 4.0]
    labels = [10.0, 20.0, 30.0, 40.0]
    assert math.isclose(rank_ic(predictions, labels), 1.0)


def test_rank_ic_is_none_rather_than_zero_when_nothing_can_be_ranked():
    assert rank_ic([1.0, 1.0, 1.0], [1.0, 2.0, 3.0]) is None
    assert rank_ic([1.0], [1.0]) is None


def test_pinball_loss_is_zero_for_a_perfect_q50_forecast():
    assert pinball_loss([1.0, 2.0], [1.0, 2.0], 0.5) == 0.0


def test_pinball_loss_penalizes_underprediction_more_at_a_high_quantile():
    under = pinball_loss([0.0], [1.0], 0.9)  # predicted below the true value
    over = pinball_loss([2.0], [1.0], 0.9)  # predicted above it, by the same margin
    assert under > over


def test_coverage_and_interval_width():
    lower, upper, labels = [-1.0, -1.0], [1.0, 1.0], [0.0, 5.0]
    assert coverage(lower, upper, labels) == 0.5
    assert interval_width(lower, upper) == 2.0


def test_bias_is_the_signed_mean_error():
    assert bias([1.0, 1.0], [0.0, 2.0]) == 0.0
    assert bias([2.0, 2.0], [0.0, 0.0]) == 2.0


def test_evaluate_counts_nan_labels_as_failures_without_crashing():
    diagnostics = evaluate(
        q10=[-1.0, -1.0, -1.0],
        q50=[0.0, 0.0, 0.0],
        q90=[1.0, 1.0, 1.0],
        labels=[0.1, math.nan, -0.1],
    )
    assert diagnostics.n == 3 and diagnostics.failures == 1
    assert diagnostics.coverage == 1.0  # computed over the two clean rows only


def test_by_regime_groups_values_by_their_parallel_regime_label():
    grouped = by_regime([1.0, 2.0, 3.0], ["calm", "volatile", "calm"])
    assert grouped == {"calm": [1.0, 3.0], "volatile": [2.0]}


# --- synthetic scenarios: signal where present, no signal where absent -------------------------


def test_a_known_predictive_relationship_is_detected():
    random.seed(0)
    x = [random.uniform(-1, 1) for _ in range(300)]
    labels = [0.8 * v + random.gauss(0, 0.05) for v in x]
    assert rank_ic(x, labels) > 0.8


def test_no_predictive_structure_gives_a_rank_ic_near_zero():
    random.seed(1)
    x = [random.uniform(-1, 1) for _ in range(300)]
    labels = [random.gauss(0, 1) for _ in range(300)]
    ic = rank_ic(x, labels)
    assert ic is not None and abs(ic) < 0.15  # no signal was planted; none should be manufactured


def test_a_regime_shift_is_visible_when_scored_separately_per_regime():
    random.seed(2)
    before = [(v, 0.8 * v + random.gauss(0, 0.05)) for v in (random.uniform(-1, 1) for _ in range(150))]
    after = [(v, -0.8 * v + random.gauss(0, 0.05)) for v in (random.uniform(-1, 1) for _ in range(150))]
    x = [v for v, _ in before] + [v for v, _ in after]
    labels = [y for _, y in before] + [y for _, y in after]
    regimes = ["before"] * 150 + ["after"] * 150
    pooled_ic = rank_ic(x, labels)
    by_x, by_y = by_regime(x, regimes), by_regime(labels, regimes)  # type: ignore[arg-type]
    before_ic = rank_ic(by_x["before"], by_y["before"])
    after_ic = rank_ic(by_x["after"], by_y["after"])
    assert before_ic > 0.5 and after_ic < -0.5  # the flip is visible per-regime
    assert abs(pooled_ic) < max(before_ic, -after_ic)  # pooling masks it, as it should


def test_missing_data_rows_are_counted_as_failures_not_silently_scored_as_zero():
    labels = [0.1, math.nan, math.nan, -0.1]
    diagnostics = evaluate(q10=[0.0] * 4, q50=[0.0] * 4, q90=[0.0] * 4, labels=labels)
    assert diagnostics.failures == 2 and diagnostics.n == 4
