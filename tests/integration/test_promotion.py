"""M5-03/M5-04: promotion approval, rollback, and activation in a new paper run, hardened.

`approve()` now requires a closed, non-empty shadow run and re-derives the trial's eligibility
from scratch via `shadow.check_eligibility` (sealed generation, genuine holdout claim, reproduced
backtest, recomputed gates verdict), never trusting a stored "passed" string. No genuine `PASSED`
trial exists anywhere in this codebase yet (see tests/integration/test_shadow.py's own module
docstring and docs/C_SHADOW_CALIBRATION.md) -- every real register -> backtest -> evaluate_generation
run produces INCONCLUSIVE or REJECTED, and no trial here is ever a member of a *sealed* generation
either, so `check_eligibility` legitimately refuses every real trial in this codebase right now.

`test_approve_refuses_an_ineligible_trial_honestly` demonstrates exactly that refusal for real,
against the real public `approve()` entry point -- the honest, blocked outcome this hardening is
supposed to produce. To exercise `approve()`'s *other* mechanics (the write itself, staleness,
duplicates, activation, rollback) without a genuine witness, the tests that need a successful
promotion monkeypatch `shadow.check_eligibility`/`shadow.verify` to report success for that one
call -- the same technique `test_learning_loop.py` already uses to plant a controlled finding
(`monkeypatch.setattr(integrity, "scan_leakage", ...)`). This never touches `trader.promotion`'s own
code: every check `approve()` actually performs around that monkeypatch (closed, non-empty, not
already promoted, not stale, human reviewer) still runs for real. No eligibility bypass exists in
`trader.promotion`, `trader.cli`, or `trader.api` themselves (tests/security/test_boundaries.py
enforces the module never reaching `trader.api` at all).
"""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from datetime import date as date_cls
from pathlib import Path

import pytest
from sqlalchemy import insert, text, update

from trader import experiments, promotion, researcher, shadow
from trader.data.providers import SyntheticProvider
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.domain import DataKind
from trader.errors import Conflict, NotFound
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services, code_hash, source_revision
from trader.paper import store
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates

HUMAN = "human:test"
GATES_PATH = Path("configs/experiments/evaluation_gates.synthetic.yaml")
START_INDEX = 300
WINDOW_SESSIONS = 50


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _allow_promotion(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test-only: makes `shadow.check_eligibility`/`shadow.verify` report success for whatever
    `approve()` calls next, so this file's own mechanics tests can reach `approve()`'s write phase
    (staleness, duplicates, resolved-run binding) without a genuine PASSED witness. See this
    module's own docstring."""
    monkeypatch.setattr(
        shadow, "check_eligibility", lambda *a, **k: shadow.EligibilityCheck(True, None, None)
    )
    monkeypatch.setattr(shadow, "verify", lambda *a, **k: shadow.ShadowReproducibilityCheck(True, ()))


def _fixture(
    tmp_path, *, close: bool = True, steps: int = 5, lineage: str = "promotion-fixture",
    services: Services | None = None, max_names_step: int = 2,
):  # fmt: skip
    """A real dataset, a real registered trial (champion vs. a `max_names`-bounded challenger), and
    a real, test-only-created shadow run over it -- mirroring `shadow.start()`'s own internal
    creation steps, skipping only `check_eligibility`, the same documented pattern
    `test_shadow.py`'s own `_start_bypassing_eligibility` already establishes. The trial's own
    verdict is inserted directly as 'passed'. Pass an existing `services` (and a fresh `lineage`) to
    build a *second* shadow run against the same champion, dataset and database -- needed to test
    staleness, which is a property of one database's own promotion history."""
    if services is None:
        services = Services(tmp_path)
        services.ingest(SyntheticProvider(seed=11))
    with services.engine.connect() as c:
        snapshot_id = c.execute(t.snapshots.select()).mappings().first()["id"]
    champion = StrategyConfig()
    policy = load_policy()
    gates = load_gates(GATES_PATH)
    hypothesis = researcher.Hypothesis(
        weakness="promotion-fixture: a bounded max_names step, mechanics only",
        evidence=(), field="max_names", old_value=champion.max_names,
        new_value=champion.max_names - max_names_step,
        expected_improvement="test fixture only", risks="none beyond the step itself",
        experiment_criteria="promotion-fixture",
    )  # fmt: skip
    challenger = hypothesis.candidate(champion)
    champion_hash = sha256(canonical(champion.model_dump()).encode())
    challenger_hash = sha256(canonical(challenger.model_dump()).encode())
    _, data, _ = services.load(snapshot_id)
    window_start = str(data.sessions[START_INDEX])
    window_end = str(data.sessions[START_INDEX + WINDOW_SESSIONS - 1])
    gates_hash_value = gates_hash(gates)

    with services.engine.begin() as c:
        trial_id = experiments.register(
            c, generation_id=f"gen-{lineage}", hypothesis=asdict(hypothesis), finding_ids=[],
            dataset_snapshot_id=snapshot_id, champion_config_hash=champion_hash,
            challenger_config_hash=challenger_hash, policy_hash=policy.hash,
            source_revision=source_revision(), window_start=window_start, window_end=window_end,
            lineage_key=lineage, seed=0, gates_hash=gates_hash_value,
        )  # fmt: skip
        experiments.record_verdict(
            c, trial_id, f"gen-{lineage}", "passed", failed_gates=[],
            metrics={"data_kind": str(DataKind.SYNTHETIC)},
        )  # fmt: skip

    window_end_index = data.sessions.index(date_cls.fromisoformat(window_end))
    window_start_session = str(data.sessions[window_end_index + 1])
    shadow_run_id = shadow.compute_shadow_run_id(
        trial_id, champion_hash, challenger_hash, policy.hash, gates_hash_value,
        snapshot_id, window_start_session,
    )  # fmt: skip
    champion_services, challenger_services = shadow._open_arm_pair(services, shadow_run_id, snapshot_id)
    champion_run_id = PaperService(champion_services).create_run(
        snapshot_id, HUMAN, strategy=champion, policy=policy, start_index=window_end_index + 1
    )
    challenger_run_id = PaperService(challenger_services).create_run(
        snapshot_id, HUMAN, strategy=challenger, policy=policy, start_index=window_end_index + 1
    )
    with store.write(services.engine) as c:
        c.execute(
            insert(t.shadow_events).values(
                shadow_run_id=shadow_run_id, trial_id=trial_id, event="created",
                champion_config_hash=champion_hash, challenger_config_hash=challenger_hash,
                champion_run_id=champion_run_id, challenger_run_id=challenger_run_id,
                policy_hash=policy.hash, gates_hash=gates_hash_value,
                dataset_snapshot_id=snapshot_id, window_start_session=window_start_session,
                code_hash=code_hash(), validation_manifest_hash="test-only-promotion-fixture",
                actor=HUMAN, at=_now(),
            )
        )  # fmt: skip
    if steps:
        shadow.advance(services, shadow_run_id, steps, request_id="fixture-advance", actor=HUMAN)
    if close:
        shadow.close(services, shadow_run_id, "mechanics test fixture", actor=HUMAN)
    return services, shadow_run_id, trial_id, champion, challenger, policy, gates


# --- hardening: closed / non-empty / genuinely-eligible refusals, no bypass -------------------


def test_approve_refuses_a_shadow_run_that_is_not_closed(tmp_path):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path, close=False)
    with pytest.raises(Conflict, match="is not closed"):
        promotion.approve(
            services, shadow_run_id, champion=champion, policy=policy, gates=gates,
            reviewed_by=HUMAN, note="n",
        )  # fmt: skip


def test_approve_refuses_an_empty_shadow_run(tmp_path):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path, steps=0, close=True)
    with pytest.raises(Conflict, match="no recorded steps"):
        promotion.approve(
            services, shadow_run_id, champion=champion, policy=policy, gates=gates,
            reviewed_by=HUMAN, note="n",
        )  # fmt: skip


def test_approve_refuses_an_ineligible_trial_honestly(tmp_path):
    """The real, unmonkeypatched refusal: no trial in this codebase belongs to a sealed
    generation, so `check_eligibility` correctly refuses it -- the honest, blocked outcome this
    hardening is meant to produce. No calibration search follows from this; it is the expected
    result for the research preview, not a gap to close."""
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    with pytest.raises(Conflict, match="not genuinely eligible"):
        promotion.approve(
            services, shadow_run_id, champion=champion, policy=policy, gates=gates,
            reviewed_by=HUMAN, note="n",
        )  # fmt: skip


def test_only_a_human_may_approve(tmp_path):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    with pytest.raises(Conflict, match="only a human"):
        promotion.approve(
            services, shadow_run_id, champion=champion, policy=policy, gates=gates,
            reviewed_by="agent:auto", note="n",
        )  # fmt: skip


def test_an_unknown_shadow_run_is_not_found(tmp_path):
    services = Services(tmp_path)
    services.ingest(SyntheticProvider(seed=1))
    with pytest.raises(NotFound):
        promotion.approve(
            services, "no-such-shadow-run", champion=StrategyConfig(), policy=load_policy(),
            gates=load_gates(GATES_PATH), reviewed_by=HUMAN, note="n",
        )  # fmt: skip


# --- mechanics: the write phase, staleness, duplicates, activation, rollback ------------------


def test_approve_promotes_and_binds_a_resolvable_run(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, challenger, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    assert promotion.current_champion(services) is None
    promotion_id = promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates,
        reviewed_by=HUMAN, note="mechanics test",
    )  # fmt: skip
    events = promotion.list_events(services)
    assert len(events) == 1
    row = events[0]
    assert row["promotion_id"] == promotion_id
    assert row["event"] == "approved"
    assert row["reviewed_by"] == HUMAN
    assert row["new_resolved_run_id"] is not None
    assert row["new_resolved_shadow_run_id"] == shadow_run_id
    assert row["prior_resolved_run_id"] is not None  # the baseline champion's own arm run, never null
    assert promotion.current_champion(services) == row["new_champion_config_hash"]
    resolved, resolved_hash = promotion.resolve_champion_strategy(services)
    assert resolved == challenger
    assert resolved_hash == row["new_champion_config_hash"]


def test_a_shadow_run_cannot_be_promoted_twice(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates, reviewed_by=HUMAN, note="n"
    )
    with pytest.raises(Conflict, match="already been promoted"):
        promotion.approve(
            services, shadow_run_id, champion=champion, policy=policy, gates=gates,
            reviewed_by=HUMAN, note="n",
        )  # fmt: skip


def test_a_stale_champion_baseline_is_rejected(tmp_path, monkeypatch):
    """Two shadow runs built against the *same* original champion, in the same database. Once the
    first is promoted, the second's own champion arm no longer matches the currently active
    champion -- it must be re-shadowed against the new one before it can be approved."""
    services, shadow_run_id_a, _, champion, _, policy, gates = _fixture(tmp_path, lineage="stale-a")
    _, shadow_run_id_b, _, champion_b, _, policy_b, gates_b = _fixture(
        tmp_path, services=services, lineage="stale-b", max_names_step=3
    )
    _allow_promotion(monkeypatch)
    promotion.approve(
        services, shadow_run_id_a, champion=champion, policy=policy, gates=gates,
        reviewed_by=HUMAN, note="first promotion",
    )  # fmt: skip
    with pytest.raises(Conflict, match="stale champion"):
        promotion.approve(
            services, shadow_run_id_b, champion=champion_b, policy=policy_b, gates=gates_b,
            reviewed_by=HUMAN, note="n",
        )  # fmt: skip


def test_rollback_restores_the_real_baseline_champion_not_null(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    champion_hash = sha256(canonical(champion.model_dump()).encode())
    promotion_id = promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates,
        reviewed_by=HUMAN, note="n",
    )  # fmt: skip
    promotion.rollback(services, promotion_id, reviewed_by=HUMAN, reason="mechanics test rollback")
    events = promotion.list_events(services)
    assert [e["event"] for e in events] == ["approved", "rolled_back"]
    rollback_row = events[1]
    assert rollback_row["new_champion_config_hash"] == champion_hash  # never null
    assert rollback_row["new_resolved_run_id"] is not None
    assert promotion.current_champion(services) == champion_hash
    resolved, resolved_hash = promotion.resolve_champion_strategy(services)
    assert resolved == champion
    assert resolved_hash == champion_hash


def test_only_a_human_may_roll_back(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion_id = promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates, reviewed_by=HUMAN, note="n"
    )
    with pytest.raises(Conflict, match="only a human"):
        promotion.rollback(services, promotion_id, reviewed_by="agent:auto", reason="n")


def test_a_promotion_cannot_be_rolled_back_twice(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion_id = promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates, reviewed_by=HUMAN, note="n"
    )
    promotion.rollback(services, promotion_id, reviewed_by=HUMAN, reason="n")
    with pytest.raises(Conflict, match="already rolled back"):
        promotion.rollback(services, promotion_id, reviewed_by=HUMAN, reason="n")


def test_rolling_back_an_unknown_promotion_is_not_found(tmp_path):
    services, *_ = _fixture(tmp_path)
    with pytest.raises(NotFound):
        promotion.rollback(services, "no-such-promotion", reviewed_by=HUMAN, reason="n")


def test_the_promotion_a_rollback_reverses_is_never_edited(tmp_path, monkeypatch):
    """CLAUDE.md invariant 4: append-only. A rollback must never touch the row it reverses."""
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion_id = promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates,
        reviewed_by=HUMAN, note="original note",
    )  # fmt: skip
    before = promotion.list_events(services)[0]
    promotion.rollback(services, promotion_id, reviewed_by=HUMAN, reason="n")
    after = promotion.list_events(services)[0]
    assert before == after


# --- activation: a separate, explicit human action, never automatic from approve() ------------


def test_activation_requires_its_own_separate_human_action(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, challenger, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates, reviewed_by=HUMAN, note="n"
    )
    # approve() alone never starts a paper run.
    with services.engine.connect() as c:
        pre_run_count = len(list(c.execute(t.paper_runs.select())))
    assert pre_run_count == 0
    with pytest.raises(Conflict, match="only a human"):
        promotion.activate_in_new_paper_run(services, reviewed_by="agent:auto", policy=policy)
    run_id = promotion.activate_in_new_paper_run(services, reviewed_by=HUMAN, policy=policy)
    with services.engine.connect() as c:
        row = c.execute(t.paper_runs.select().where(t.paper_runs.c.id == run_id)).mappings().one()
    assert StrategyConfig.model_validate(json.loads(row["config_json"])["strategy"]) == challenger


def test_activation_leaves_every_existing_run_ledger_and_risk_state_untouched(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, _, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates, reviewed_by=HUMAN, note="n"
    )
    with services.engine.connect() as c:
        before_runs = sorted(r["id"] for r in c.execute(t.paper_runs.select()).mappings())
        before_ledger = list(c.execute(t.paper_ledger.select()).mappings())
        before_risk = list(c.execute(t.risk_events.select()).mappings())
    promotion.activate_in_new_paper_run(services, reviewed_by=HUMAN, policy=policy)
    with services.engine.connect() as c:
        after_runs = sorted(r["id"] for r in c.execute(t.paper_runs.select()).mappings())
        after_ledger = list(c.execute(t.paper_ledger.select()).mappings())
        after_risk = list(c.execute(t.risk_events.select()).mappings())
    assert set(before_runs) <= set(after_runs)  # additive only -- nothing existing removed or changed
    assert before_ledger == []  # the outer `services` database never had a run before activation
    assert before_risk == []
    assert after_ledger == []  # the new run is additive and starts with no fills yet either
    assert after_risk == []
    assert len(after_runs) == len(before_runs) + 1


def test_activation_with_no_promotion_is_not_found(tmp_path):
    services = Services(tmp_path)
    services.ingest(SyntheticProvider(seed=1))
    with pytest.raises(NotFound):
        promotion.activate_in_new_paper_run(services, reviewed_by=HUMAN, policy=load_policy())


def test_resolve_champion_strategy_rejects_a_tampered_pinned_run(tmp_path, monkeypatch):
    services, shadow_run_id, _, champion, challenger, policy, gates = _fixture(tmp_path)
    _allow_promotion(monkeypatch)
    promotion.approve(
        services, shadow_run_id, champion=champion, policy=policy, gates=gates, reviewed_by=HUMAN, note="n"
    )
    row = promotion.list_events(services)[0]
    with services.engine.connect() as c:
        created = shadow._created(c, shadow_run_id)
    _, challenger_services = shadow._open_arm_pair(services, shadow_run_id, created["dataset_snapshot_id"])
    tampered_strategy = StrategyConfig(max_names=1)
    assert tampered_strategy != challenger
    # `paper_runs` is append-only (migration 0002's own trigger) exactly like every other history
    # table in this codebase; simulating a tampered/corrupted row -- the only way this could ever
    # happen in practice, out-of-band of the ORM entirely -- means dropping that trigger in this
    # one throwaway test database only, never in production code.
    with challenger_services.engine.begin() as c:
        c.execute(text("DROP TRIGGER paper_runs_no_update"))
        c.execute(
            update(t.paper_runs)
            .where(t.paper_runs.c.id == row["new_resolved_run_id"])
            .values(config_json='{"strategy": ' + tampered_strategy.model_dump_json() + ", \"policy\": {}}")
        )
    with pytest.raises(Conflict, match="tampered with or corrupted"):
        promotion.resolve_champion_strategy(services)
