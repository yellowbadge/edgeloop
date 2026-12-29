from datetime import date

import pytest

from tests.conftest import weekdays
from trader.data.universe import decision_sessions
from trader.validation.protocol import (
    holm_rejections,
    matured_decision_dates,
    p_value,
    required_history_sessions,
)


def test_one_decision_date_is_one_observation_and_the_last_labels_are_immature():
    calendar = weekdays(date(2024, 1, 1), 3 * 252 + 1)
    decisions = decision_sessions(tuple(calendar))
    matured = matured_decision_dates(calendar, decisions, calendar[0], calendar[-1])
    assert 150 <= len(matured) <= 156
    assert matured[-1] <= calendar[-7]


def test_history_requirement_is_about_six_years():
    assert required_history_sessions() == 252 + 504 + 6 + 5 + 744


def test_holm_uses_the_declared_family_not_just_reported_trials():
    assert holm_rejections({"a": 0.004}, family_size=1) == {"a"}
    assert holm_rejections({"a": 0.004}, family_size=20) == set()
    assert holm_rejections({"a": 0.001, "b": 0.02}, family_size=2) == {"a", "b"}
    with pytest.raises(ValueError):
        holm_rejections({"a": 0.1, "b": 0.2}, family_size=1)


def test_p_value_is_seeded_and_separates_signal_from_noise():
    noise = [((i * 37) % 11 - 5) / 1000 for i in range(200)]
    shifted = [d + 0.002 for d in noise]
    assert p_value(noise, seed=1, resamples=500) == p_value(noise, seed=1, resamples=500) > 0.2
    assert p_value(shifted, seed=1, resamples=500) < 0.01
