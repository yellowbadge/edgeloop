"""M3-04: the append-only model/version registry. Round-trips every model kind without ever
calling pickle or joblib, refuses a tampered artifact, and never allows an UPDATE or DELETE."""

import pytest
from sqlalchemy import text

from trader.data.providers import SyntheticProvider
from trader.learning.models import LightGBMQuantileForecaster, RidgeForecaster, no_skill, rule_based
from trader.registry import ArtifactIntegrityError, load, register


@pytest.fixture
def snapshot_id(services):
    snapshot_id, _ = services.ingest(SyntheticProvider())
    return snapshot_id


def _row():
    from tests.unit.test_learning_models import _row as make_row

    return make_row


def test_no_skill_and_rule_based_round_trip_with_no_artifact(services, snapshot_id):
    for kind, fn in (("no_skill", no_skill), ("rule_based", rule_based)):
        with services.engine.begin() as c:
            version_id = register(
                c,
                kind=kind,
                dataset_snapshot_id=snapshot_id,
                split={"train": 1},
                config={},
                source_revision="test",
                model=None,
                metrics={"rank_ic": 0.0},
            )
        with services.engine.connect() as c:
            restored = load(c, version_id)
        rows = [_row()(mom=0.1)]
        assert restored.predict(rows) == fn(rows)


def test_ridge_round_trips_to_identical_predictions(services, snapshot_id):
    rows = [_row()(mom=m / 10) for m in range(-5, 6)]
    labels = [0.2 * r.mom_126_5 for r in rows]
    model = RidgeForecaster(alpha=0.5, seed=0).fit(rows, labels)
    with services.engine.begin() as c:
        version_id = register(
            c,
            kind="ridge",
            dataset_snapshot_id=snapshot_id,
            split={"train": 1},
            config={"alpha": 0.5},
            source_revision="test",
            model=model,
            metrics={"rank_ic": 0.9},
        )
    with services.engine.connect() as c:
        restored = load(c, version_id)
    assert restored.predict(rows) == model.predict(rows)


def test_lightgbm_quantile_round_trips_to_identical_predictions(services, snapshot_id):
    rows = [_row()(mom=m / 20) for m in range(-30, 30)]
    labels = [0.1 * r.mom_126_5 for r in rows]
    model = LightGBMQuantileForecaster(seed=3, n_estimators=10).fit(rows, labels)
    with services.engine.begin() as c:
        version_id = register(
            c,
            kind="lightgbm_quantile",
            dataset_snapshot_id=snapshot_id,
            split={"train": 1},
            config={"seed": 3},
            source_revision="test",
            model=model,
            metrics={"rank_ic": 0.8},
        )
    with services.engine.connect() as c:
        restored = load(c, version_id)
    expected = model.predict(rows)
    actual = restored.predict(rows)
    assert actual.q10 == expected.q10 and actual.q50 == expected.q50 and actual.q90 == expected.q90


def test_model_versions_is_append_only(services, snapshot_id):
    with services.engine.begin() as c:
        register(
            c,
            kind="no_skill",
            dataset_snapshot_id=snapshot_id,
            split={"train": 1},
            config={},
            source_revision="test",
            model=None,
            metrics={},
        )
    for statement in ("DELETE FROM model_versions", "UPDATE model_versions SET kind = kind"):
        with pytest.raises(Exception, match="append-only"), services.engine.begin() as c:
            c.execute(text(statement))


def test_hash_mismatch_raises_artifact_integrity_error(services, snapshot_id, monkeypatch):
    from trader import registry as registry_module

    monkeypatch.setattr(registry_module, "sha256", lambda data: "wrong")
    with services.engine.begin() as c:
        version_id = register(
            c,
            kind="no_skill",
            dataset_snapshot_id=snapshot_id,
            split={"train": 1},
            config={},
            source_revision="test",
            model=None,
            metrics={},
        )
    monkeypatch.undo()
    with services.engine.connect() as c, pytest.raises(ArtifactIntegrityError):
        load(c, version_id)
