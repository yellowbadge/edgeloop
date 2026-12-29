"""M4-02: the Researcher turns Critic findings into bounded, declarative `StrategyConfig` diffs."""

import pytest

from trader.critic import Finding
from trader.researcher import ALLOWED_FIELDS, BoundsExceeded, propose
from trader.signals.baseline import StrategyConfig

CHAMPION = StrategyConfig()


def _finding(category, pattern="some pattern", **kw):
    return Finding(
        id="f1",
        category=category,
        decision_ids=(),
        sample_count=kw.pop("sample_count", 10),
        observation=kw.pop("observation", "an observation"),
        pattern=pattern,
        uncertainty=kw.pop("uncertainty", "some uncertainty"),
    )


def test_a_forecast_error_finding_with_a_pattern_proposes_a_tighter_selection():
    hyps = propose([_finding("forecast_error")], CHAMPION)
    fields = {h.field for h in hyps}
    assert fields <= set(ALLOWED_FIELDS)
    assert any(h.field == "max_names" and h.new_value < h.old_value for h in hyps)


def test_a_finding_with_no_pattern_proposes_nothing():
    no_pattern = Finding("f2", "forecast_error", (), 10, "obs", None, "uncertain")
    assert propose([no_pattern], CHAMPION) == []


def test_drawdown_concentration_proposes_a_smaller_target_weight():
    hyps = propose([_finding("drawdown_concentration")], CHAMPION)
    assert any(h.field == "target_weight" and h.new_value < CHAMPION.target_weight for h in hyps)


def test_missed_opportunity_proposes_a_looser_volatility_filter():
    hyps = propose([_finding("missed_opportunity")], CHAMPION)
    assert any(h.field == "max_vol" and h.new_value > CHAMPION.max_vol for h in hyps)


def test_entry_exit_quality_is_diagnostic_only_and_proposes_nothing():
    assert propose([_finding("entry_exit_quality")], CHAMPION) == []


def test_every_candidate_builds_a_valid_strategy_config():
    for hypothesis in propose([_finding("forecast_error"), _finding("drawdown_concentration")], CHAMPION):
        candidate = hypothesis.candidate(CHAMPION)
        assert isinstance(candidate, StrategyConfig)
        assert candidate.id == CHAMPION.id  # only the named field changed


def test_max_candidates_bounds_the_output():
    findings = [
        _finding("forecast_error"),
        _finding("drawdown_concentration"),
        _finding("missed_opportunity"),
    ]
    assert len(propose(findings, CHAMPION, max_candidates=1)) == 1


def test_duplicate_field_value_pairs_are_not_proposed_twice():
    findings = [_finding("forecast_error"), _finding("forecast_error")]
    hyps = propose(findings, CHAMPION, max_candidates=10)
    pairs = [(h.field, h.new_value) for h in hyps]
    assert len(pairs) == len(set(pairs))


def test_a_step_that_would_leave_the_declared_bounds_is_refused_not_clamped():
    extreme = StrategyConfig(target_weight=0.001)
    with pytest.raises(BoundsExceeded):
        from trader.researcher import _try

        _try(extreme, "target_weight", -0.5)
