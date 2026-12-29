"""M3 acceptance: the research diagnostics report, end to end on a full synthetic dataset."""

from trader.data.providers import SyntheticProvider
from trader.orchestration.research import list_model_versions, run_diagnostics


def test_run_diagnostics_fits_every_model_and_registers_each_as_a_version(services):
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=1))
    report = run_diagnostics(services, snapshot_id, seed=0)
    assert report.dataset_snapshot_id == snapshot_id
    kinds = {m.kind for m in report.models}
    assert kinds == {"no_skill", "rule_based", "ridge", "lightgbm_quantile"}
    for model in report.models:
        assert model.n_test > 0 and model.diagnostics.n == model.n_test
        assert model.version_id  # registered, not just computed in memory


def test_the_no_skill_model_never_shows_a_rank_ic_since_every_prediction_is_identical(services):
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=1))
    report = run_diagnostics(services, snapshot_id, seed=0)
    no_skill = next(m for m in report.models if m.kind == "no_skill")
    assert no_skill.diagnostics.rank_ic is None


def test_list_model_versions_is_read_only_and_reflects_what_run_diagnostics_registered(services):
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=1))
    assert list_model_versions(services, snapshot_id) == []
    report = run_diagnostics(services, snapshot_id, seed=0)
    rows = list_model_versions(services, snapshot_id)
    assert {r["id"] for r in rows} == {m.version_id for m in report.models}
    assert all("artifact_text" not in r for r in rows)  # the view never leaks the raw model text


def test_list_model_versions_filters_by_dataset_snapshot(services):
    a, _ = services.ingest(SyntheticProvider(seed=1))
    b, _ = services.ingest(SyntheticProvider(seed=2))
    run_diagnostics(services, a, seed=0)
    assert list_model_versions(services, a) and not list_model_versions(services, b)
