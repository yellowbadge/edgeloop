"""M5-01 (EL-030): `trader.orchestration.integrity` re-checks what `evaluate_generation` used to
assume by construction. `scan_leakage` is tested directly here with a hand-built dataset and
decision row so a genuine late-available bar is caught; `verify_reproducibility`'s fail-closed
behavior on a bad hash or a malformed hypothesis is covered without needing a real backtest. The
reproduced=True path is exercised end to end in tests/integration/test_learning_loop.py, which
runs real generations through the full pipeline."""

from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import create_engine, insert

from trader.db import schema as t
from trader.domain import Bar, DataKind, Dataset, Instrument
from trader.orchestration import integrity
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates

INSTRUMENT = Instrument(id="RELIANCE", symbol="RELIANCE", active_from=date(2020, 1, 1))
SESSIONS = tuple(date(2024, 1, d) for d in range(1, 11))
GATES = load_gates(Path("configs/experiments/evaluation_gates.synthetic.yaml"))


def _engine():
    engine = create_engine("sqlite://")
    t.metadata.create_all(engine)
    return engine


def _dataset(bars: tuple[Bar, ...]) -> Dataset:
    return Dataset(
        kind=DataKind.SYNTHETIC, provider_id="test", sessions=SESSIONS, instruments=(INSTRUMENT,), bars=bars
    )


def _insert_decision(engine, *, run_id: str, session: date, instrument_id: str) -> None:
    with engine.begin() as c:
        c.execute(
            insert(t.decisions).values(
                decision_id=f"d-{session}",
                run_id=run_id,
                instrument_id=instrument_id,
                session=str(session),
                action="HOLD",
                reason_code="test",
                rank=1,
                current_shares=0,
                target_shares=0,
                requested=0,
                approved=0,
                risk_outcome="approved",
                risk_codes_json="[]",
                detail_json="{}",
            )
        )


def test_scan_leakage_is_silent_when_every_bar_was_available_by_its_own_cutoff():
    engine = _engine()
    bar = Bar(
        instrument_id="RELIANCE",
        session=SESSIONS[0],
        available_at=datetime(2024, 1, 1, 10, 0, tzinfo=UTC),  # at the market close, well inside cutoff
        high=100,
        low=90,
        close=95,
        volume=1000,
    )
    _insert_decision(engine, run_id="run-1", session=SESSIONS[0], instrument_id="RELIANCE")
    with engine.connect() as c:
        findings = integrity.scan_leakage(c, _dataset((bar,)), "run-1")
    assert findings == []


def test_scan_leakage_catches_a_decision_keyed_to_a_bar_not_yet_available():
    """docs/EXPERIMENT_DESIGN.md's C-LEAK shape: a bar whose `available_at` falls after the
    decision session's own cutoff (12:30 IST) -- the data could not legitimately have been seen
    when the decision was made."""
    engine = _engine()
    late_bar = Bar(
        instrument_id="RELIANCE",
        session=SESSIONS[0],
        available_at=datetime(2024, 1, 1, 13, 0, tzinfo=UTC),  # after the 12:30 cutoff
        high=100,
        low=90,
        close=95,
        volume=1000,
    )
    _insert_decision(engine, run_id="run-leak", session=SESSIONS[0], instrument_id="RELIANCE")
    with engine.connect() as c:
        findings = integrity.scan_leakage(c, _dataset((late_bar,)), "run-leak")
    assert len(findings) == 1
    assert "RELIANCE" in findings[0] and str(SESSIONS[0]) in findings[0]


def test_scan_leakage_ignores_decisions_in_other_runs():
    engine = _engine()
    late_bar = Bar(
        instrument_id="RELIANCE",
        session=SESSIONS[0],
        available_at=datetime(2024, 1, 1, 13, 0, tzinfo=UTC),
        high=100,
        low=90,
        close=95,
        volume=1000,
    )
    _insert_decision(engine, run_id="some-other-run", session=SESSIONS[0], instrument_id="RELIANCE")
    with engine.connect() as c:
        findings = integrity.scan_leakage(c, _dataset((late_bar,)), "run-not-this-one")
    assert findings == []


class _StubServices:
    """verify_reproducibility must never touch either database -- the original `services` or an
    isolated rerun database -- once an early fail-closed check (incomplete manifest, malformed
    hypothesis, or a hash mismatch) has already found a reason to reject the trial."""

    def __getattr__(self, name):
        raise AssertionError(f"should not have touched Services.{name}")


def test_verify_reproducibility_fails_closed_on_a_champion_hash_mismatch():
    champion = StrategyConfig()
    check = integrity.verify_reproducibility(
        _StubServices(),
        _StubServices(),
        _dataset(()),
        dataset_snapshot_id="snap",
        actor="human:test",
        champion=champion,
        policy=load_policy(),
        gates=GATES,
        registered={
            "hypothesis": {
                "weakness": "w",
                "evidence": ["f1"],
                "field": "max_names",
                "old_value": 10,
                "new_value": 12,
                "expected_improvement": "x",
                "risks": "x",
                "experiment_criteria": "x",
            },
            "champion_config_hash": "not-the-real-hash",
            "challenger_config_hash": "also-not-real",
            "window_start": str(SESSIONS[0]),
            "window_end": str(SESSIONS[-1]),
            "seed": 0,
            "gates_hash": gates_hash(GATES),
        },
        stored_metrics={},
    )
    assert check.reproduced is False
    assert check.challenger_run_id is None
    assert "champion_config_hash mismatch" in check.reasons[0]


def test_verify_reproducibility_fails_closed_on_a_malformed_hypothesis():
    check = integrity.verify_reproducibility(
        _StubServices(),
        _StubServices(),
        _dataset(()),
        dataset_snapshot_id="snap",
        actor="human:test",
        champion=StrategyConfig(),
        policy=load_policy(),
        gates=GATES,
        registered={
            "hypothesis": {"variant": 1},  # not a real Hypothesis -- e.g. a fabricated test fixture
            "champion_config_hash": "x",
            "challenger_config_hash": "y",
            "window_start": str(SESSIONS[0]),
            "window_end": str(SESSIONS[-1]),
            "seed": 0,
            "gates_hash": gates_hash(GATES),
        },
        stored_metrics={},
    )
    assert check.reproduced is False
    assert check.challenger_run_id is None
    assert "malformed hypothesis" in check.reasons[0]


def test_verify_reproducibility_rejects_an_incomplete_manifest():
    check = integrity.verify_reproducibility(
        _StubServices(),
        _StubServices(),
        _dataset(()),
        dataset_snapshot_id="snap",
        actor="human:test",
        champion=StrategyConfig(),
        policy=load_policy(),
        gates=GATES,
        registered={
            "hypothesis": {"weakness": "w"},
            "champion_config_hash": "x",
            # challenger_config_hash and window bounds are missing entirely.
        },
        stored_metrics={},
    )
    assert check.reproduced is False
    assert check.challenger_run_id is None
    assert "incomplete manifest" in check.reasons[0]
