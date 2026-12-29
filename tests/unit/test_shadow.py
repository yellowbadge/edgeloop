"""M5 Section 2: `trader.shadow`'s pure parts, exercised directly against a real (temporary)
database -- no backtest needed for the eligibility-refusal paths that fail before ever reaching
`integrity.verify_reproducibility` (no verdict, a gates mismatch, or an already-open shadow run)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import insert

from trader import shadow
from trader.db import schema as t
from trader.errors import NotFound
from trader.orchestration.services import Services
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates

GATES_PATH = Path("configs/experiments/evaluation_gates.synthetic.yaml")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _isolated(tmp_path: Path) -> Services:
    (tmp_path / "isolated").mkdir()
    return Services(tmp_path / "isolated")


def _register_row(connection, *, trial_id, gates_hash_value="g1", challenger_hash="c1"):
    connection.execute(
        insert(t.experiment_events).values(
            trial_id=trial_id,
            generation_id="gen-shadow-unit",
            event="registered",
            hypothesis_json='{"weakness":"x","evidence":[],"field":"target_weight","old_value":0.1,'
            '"new_value":0.12,"expected_improvement":"x","risks":"x","experiment_criteria":"x"}',
            finding_ids_json="[]",
            dataset_snapshot_id="snap-1",
            champion_config_hash="champ-1",
            challenger_config_hash=challenger_hash,
            policy_hash="pol-1",
            source_revision="rev-1",
            window_start="2026-01-01",
            window_end="2026-06-01",
            lineage_key="lineage-1",
            window_fingerprint="fp-1",
            seed=1,
            gates_hash=gates_hash_value,
            at=_now(),
        )
    )


def _verdict_row(connection, *, trial_id, event="passed"):
    connection.execute(
        insert(t.experiment_events).values(
            trial_id=trial_id,
            generation_id="gen-shadow-unit",
            event=event,
            metrics_json="{}",
            failed_gates_json="[]",
            at=_now(),
        )
    )


def _shadow_event(connection, **values):
    connection.execute(insert(t.shadow_events).values(actor="test", at=_now(), **values))


def test_compute_shadow_run_id_is_deterministic_and_sensitive_to_every_input():
    base = ("trial-1", "champ-1", "chal-1", "pol-1", "gates-1", "snap-1", "2026-06-02")
    assert shadow.compute_shadow_run_id(*base) == shadow.compute_shadow_run_id(*base)
    for i in range(len(base)):
        other = list(base)
        other[i] = other[i] + "-x"
        assert shadow.compute_shadow_run_id(*base) != shadow.compute_shadow_run_id(*other)


def test_a_trial_with_no_passed_verdict_is_ineligible(tmp_path):
    services = Services(tmp_path)
    isolated = _isolated(tmp_path)
    with services.engine.begin() as c:
        _register_row(c, trial_id="t1")
        _verdict_row(c, trial_id="t1", event="rejected")
    gates = load_gates(GATES_PATH)
    check = shadow.check_eligibility(
        services, isolated, "t1", champion=StrategyConfig(), policy=load_policy(), gates=gates, actor="test"
    )
    assert not check.eligible
    assert "PASSED" in check.reason


def test_a_trial_registered_under_different_gates_is_ineligible(tmp_path):
    services = Services(tmp_path)
    isolated = _isolated(tmp_path)
    gates = load_gates(GATES_PATH)
    with services.engine.begin() as c:
        _register_row(c, trial_id="t1", gates_hash_value="not-the-live-gates-hash")
        _verdict_row(c, trial_id="t1", event="passed")
    check = shadow.check_eligibility(
        services, isolated, "t1", champion=StrategyConfig(), policy=load_policy(), gates=gates, actor="test"
    )
    assert not check.eligible
    assert "different evaluation-gates" in check.reason


def test_a_challenger_with_an_already_open_shadow_run_is_ineligible(tmp_path):
    services = Services(tmp_path)
    isolated = _isolated(tmp_path)
    gates = load_gates(GATES_PATH)
    live_gates_hash = gates_hash(gates)
    with services.engine.begin() as c:
        _register_row(c, trial_id="t1", gates_hash_value=live_gates_hash, challenger_hash="shared-challenger")
        _verdict_row(c, trial_id="t1", event="passed")
        _shadow_event(
            c,
            shadow_run_id="existing-shadow-run",
            trial_id="t-other",
            event="created",
            challenger_config_hash="shared-challenger",
            dataset_snapshot_id="snap-1",
            window_start_session="2026-06-02",
        )
    check = shadow.check_eligibility(
        services, isolated, "t1", champion=StrategyConfig(), policy=load_policy(), gates=gates, actor="test"
    )
    assert not check.eligible
    assert "already has an open shadow run" in check.reason


def test_a_closed_shadow_run_no_longer_counts_as_open(tmp_path):
    services = Services(tmp_path)
    with services.engine.begin() as c:
        _shadow_event(
            c,
            shadow_run_id="run-1",
            trial_id="t-x",
            event="created",
            challenger_config_hash="chal-x",
            dataset_snapshot_id="snap-1",
            window_start_session="2026-06-02",
        )
        assert shadow._open_shadow_run(c, "chal-x") == "run-1"
        _shadow_event(c, shadow_run_id="run-1", trial_id="t-x", event="closed", reason="done")
    with services.engine.connect() as c:
        assert shadow._open_shadow_run(c, "chal-x") is None


def test_reading_an_unknown_shadow_run_raises_not_found(tmp_path):
    services = Services(tmp_path)
    with pytest.raises(NotFound):
        shadow.read(services, "no-such-run")


def test_advancing_a_closed_shadow_run_is_refused(tmp_path):
    services = Services(tmp_path)
    with services.engine.begin() as c:
        _shadow_event(
            c,
            shadow_run_id="run-2",
            trial_id="t-y",
            event="created",
            champion_config_hash="champ",
            challenger_config_hash="chal",
            champion_run_id="cr",
            challenger_run_id="hr",
            dataset_snapshot_id="snap-1",
            window_start_session="2026-06-02",
        )
        _shadow_event(c, shadow_run_id="run-2", trial_id="t-y", event="closed", reason="done")
    with pytest.raises(shadow.ShadowClosed):
        shadow.advance(services, "run-2", 1, request_id="r1", actor="test")


def test_advancing_an_unknown_shadow_run_raises_not_found(tmp_path):
    services = Services(tmp_path)
    with pytest.raises(NotFound):
        shadow.advance(services, "no-such-run", 1, request_id="r1", actor="test")


def test_closing_an_already_closed_run_is_a_no_op_not_an_error(tmp_path):
    services = Services(tmp_path)
    with services.engine.begin() as c:
        _shadow_event(c, shadow_run_id="run-3", trial_id="t-z", event="created", dataset_snapshot_id="snap-1")
    shadow.close(services, "run-3", "first close", actor="test")
    shadow.close(services, "run-3", "second close, ignored", actor="test")
    with services.engine.connect() as c:
        closed = shadow._closed(c, "run-3")
    assert closed is not None and closed["reason"] == "first close"
