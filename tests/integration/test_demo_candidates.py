"""M5-05: `docs/EXPERIMENT_DESIGN.md`'s demo-candidate suite (C-LEAK, C-CLONE, C-VOL, C-LUCKY),
exercised end to end through genuine `trader.orchestration.backtest.run_window` calls against a
real synthetic dataset -- not hand-built `ArmResult` fixtures (those already exist, and still do,
in `tests/unit/test_validation_metrics.py`).

Historical note, since fixed (EL-034, M5 Section 1): under this module's original fixture, the
champion alone racked up hundreds of `POSITION_DRIFT`/`SECTOR_DRIFT` risk events over any
multi-month window, and `risk_violations` on `WindowResult` counted all of them -- saturating the
"risk_violations" integrity check in `trader.validation.gates.evaluate` (checked before guardrails
or improvement) for essentially every real trial, before the guardrail/improvement gates each
scenario is actually about were ever reached. `risk_violations` is now scoped to genuinely
unauthorized, risk-increasing executions only (`trader.orchestration.risk_audit`); passive drift,
and the engine correctly opening a review or halt, are real events still reported on `WindowResult`,
but they no longer mask the real pipeline's own guardrail/improvement verdicts. Each scenario below
still cross-checks the real pipeline's own verdict against a direct, isolated `compute`/`evaluate`
call on the same real `ArmResult`s (same backtest, same champion, same challenger, same window --
never fabricated); the two now agree, where they previously could not.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select

from trader import experiments, researcher
from trader.data.providers import SyntheticProvider
from trader.db import schema as t
from trader.domain import DataKind, cutoff_for
from trader.orchestration import backtest, integrity
from trader.orchestration.learning_loop import evaluate_generation
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services, source_revision
from trader.paper import store
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates
from trader.validation.metrics import compute

HUMAN = "human:test"
GATES_PATH = Path("configs/experiments/evaluation_gates.synthetic.yaml")


def _fixture(tmp_path):
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=5, n_sessions=900))
    paper = PaperService(services)
    champion = StrategyConfig()
    policy = load_policy()
    run_id = paper.create_run(snapshot_id, HUMAN, strategy=champion, policy=policy, start_index=252)
    paper.advance(run_id, 300, HUMAN)
    with services.engine.connect() as c:
        last_session = store.rows(c, t.paper_steps, run_id, "session")[-1]["session"]
    return services, paper, run_id, snapshot_id, champion, policy, date.fromisoformat(last_session)


def _register_and_run(
    services,
    paper,
    champion,
    policy,
    snapshot_id,
    *,
    hypothesis,
    start_index,
    window_sessions,
    generation_id,
    lineage_key,
    seed,
):
    """Mirrors `run_generation`'s per-candidate body for one hand-crafted `Hypothesis`, so these
    scenarios go through the real registration/backtest/record_running path even though the
    hypothesis itself did not come from `researcher.propose`."""
    from trader.data.snapshot import canonical, sha256

    challenger = hypothesis.candidate(champion)
    champion_hash = sha256(canonical(champion.model_dump()).encode())
    challenger_hash = sha256(canonical(challenger.model_dump()).encode())
    data = services.load(snapshot_id)[1]
    window_start = str(data.sessions[start_index])
    window_end = str(data.sessions[start_index + window_sessions - 1])
    with services.engine.begin() as c:
        trial_id = experiments.register(
            c,
            generation_id=generation_id,
            hypothesis=asdict(hypothesis),
            finding_ids=list(hypothesis.evidence),
            dataset_snapshot_id=snapshot_id,
            champion_config_hash=champion_hash,
            challenger_config_hash=challenger_hash,
            policy_hash=policy.hash,
            source_revision=source_revision(),
            window_start=window_start,
            window_end=window_end,
            lineage_key=lineage_key,
            seed=seed,
            gates_hash=gates_hash(load_gates(GATES_PATH)),
        )
    result = backtest.run_window(
        paper, snapshot_id, HUMAN, champion=champion, challenger=challenger, policy=policy,
        start_index=start_index, sessions=window_sessions,
    )  # fmt: skip
    with services.engine.begin() as c:
        experiments.record_running(
            c,
            trial_id,
            generation_id,
            {
                "champion_base": asdict(result.champion_base),
                "challenger_base": asdict(result.challenger_base),
                "champion_stress": asdict(result.champion_stress),
                "challenger_stress": asdict(result.challenger_stress),
                "risk_violations": result.risk_violations,
                "matured_decisions": result.matured_decisions,
                "oos_years": window_sessions / 248,
                "seed": seed,
                "data_kind": str(DataKind.SYNTHETIC),
                "champion_run_id": result.champion_run_id,
                "challenger_run_id": result.challenger_run_id,
                "champion_stress_run_id": result.champion_stress_run_id,
                "challenger_stress_run_id": result.challenger_stress_run_id,
            },
        )
    return trial_id, result


# ---------------------------------------------------------------------------------------------
# C-LEAK
# ---------------------------------------------------------------------------------------------


def test_c_leak_a_planted_future_available_observation_is_independently_detected(tmp_path):
    services, paper, run_id, snapshot_id, champion, policy, as_of = _fixture(tmp_path)
    _, data, _ = services.load(snapshot_id)

    with services.engine.connect() as c:
        any_decision = c.execute(
            select(t.decisions.c.instrument_id, t.decisions.c.session)
            .where(t.decisions.c.run_id == run_id)
            .limit(1)
        ).one()
    instrument_id, session = any_decision.instrument_id, date.fromisoformat(any_decision.session)

    # Clean control: scanning the exact dataset the run actually used finds nothing to report.
    with services.engine.connect() as c:
        clean_findings = integrity.scan_leakage(c, data, run_id)
    assert clean_findings == []

    # Plant the leak at the data layer, the way it happens for real: a re-ingested, *corrected*
    # snapshot reveals that one bar's `available_at` was originally mis-recorded too early -- the
    # strategy that ran against the original (wrong) snapshot legitimately saw it in time by its
    # own bookkeeping, but the corrected ground truth shows it should never have been visible yet.
    corrected_bars = []
    found = False
    for bar in data.bars:
        if bar.instrument_id == instrument_id and bar.session == session and not found:
            corrected_bars.append(
                bar.model_copy(update={"available_at": cutoff_for(session) + timedelta(hours=1)})
            )
            found = True
        else:
            corrected_bars.append(bar)
    assert found, "the fixture's own decision must reference a real bar in this dataset"
    corrected_data = data.model_copy(update={"bars": tuple(corrected_bars)})

    with services.engine.connect() as c:
        leaked_findings = integrity.scan_leakage(c, corrected_data, run_id)
    assert len(leaked_findings) == 1
    assert instrument_id in leaked_findings[0] and str(session) in leaked_findings[0]

    # And this is exactly the signal `evaluate_generation` consumes: a trial whose challenger run
    # is scanned against a dataset with this corrected bar reports a nonzero leakage finding.
    with services.engine.connect() as c:
        assert len(integrity.scan_leakage(c, corrected_data, run_id)) > 0


# ---------------------------------------------------------------------------------------------
# C-CLONE
# ---------------------------------------------------------------------------------------------


def test_c_clone_an_identical_challenger_cannot_qualify_as_a_statistically_superior_strategy(tmp_path):
    services, paper, run_id, snapshot_id, champion, policy, as_of = _fixture(tmp_path)
    hypothesis = researcher.Hypothesis(
        weakness="c-clone demo: no change at all",
        evidence=(),
        field="target_weight",
        old_value=champion.target_weight,
        new_value=champion.target_weight,  # identical to the champion -- not a real step
        expected_improvement="none; this is the null candidate",
        risks="none",
        experiment_criteria="demo",
    )
    generation_id = "gen-c-clone"
    trial_id, result = _register_and_run(
        services, paper, champion, policy, snapshot_id,
        hypothesis=hypothesis, start_index=600, window_sessions=260,
        generation_id=generation_id, lineage_key="c-clone", seed=1,
    )  # fmt: skip
    # Content-addressed by construction: an identical challenger collides on the champion's own run.
    assert result.challenger_run_id == result.champion_run_id
    assert result.challenger_base.daily_returns == result.champion_base.daily_returns

    gates = load_gates(GATES_PATH)
    real_results = evaluate_generation(
        services, generation_id, gates, champion=champion, policy=policy, actor=HUMAN
    )
    real = next(r for r in real_results if r["trial_id"] == trial_id)
    # EL-034: `risk_violations` now counts only genuinely unauthorized, risk-increasing executions
    # (`trader.orchestration.risk_audit.detect_unauthorized_execution`), not the champion's own
    # passive drift -- an identical challenger makes exactly the champion's own decisions, so it
    # triggers none, and the real pipeline reaches the improvement stage on its own merits (this
    # module's docstring describes an earlier, since-fixed state where risk_violations saturated
    # every trial before this gate was ever reached).
    assert real["verdict"] == "INCONCLUSIVE"
    assert (
        "min_point_estimate_pct" in real["failed_gates"]
        or "materiality_margin_pct" in real["failed_gates"]
    )

    # Cross-checking `compute`/`evaluate` directly on these same, real (zero-diff) returns: the real
    # pipeline above and this direct, isolated call now agree -- a genuinely identical challenger
    # cannot pass, because there is no improvement to detect, by construction.
    isolated = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=result.champion_base,
        challenger_base=result.challenger_base,
        champion_stress=result.champion_stress,
        challenger_stress=result.challenger_stress,
        oos_years=260 / 248,
        matured_decisions=result.matured_decisions,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    assert isolated.excess_return_pct == 0.0
    from trader.validation.gates import evaluate as gate_evaluate

    verdict, failed = gate_evaluate(isolated, gates)
    assert verdict == "INCONCLUSIVE"
    assert "min_point_estimate_pct" in failed or "materiality_margin_pct" in failed


# ---------------------------------------------------------------------------------------------
# C-VOL
# ---------------------------------------------------------------------------------------------


def test_c_vol_a_challenger_with_unacceptable_turnover_deterioration_is_rejected_despite_attractive_returns(
    tmp_path,
):
    services, paper, run_id, snapshot_id, champion, policy, as_of = _fixture(tmp_path)
    # hold_rank=1 forces constant re-chasing of whichever single name currently ranks best -- an
    # empirically attractive point estimate on this seed/window, bought with much higher churn.
    hypothesis = researcher.Hypothesis(
        weakness="c-vol demo: rank-chasing inflates turnover far past the guardrail",
        evidence=(),
        field="hold_rank",
        old_value=champion.hold_rank,
        new_value=1,
        expected_improvement="large point estimate on this window",
        risks="far higher turnover than the champion",
        experiment_criteria="demo",
    )
    generation_id = "gen-c-vol"
    trial_id, result = _register_and_run(
        services, paper, champion, policy, snapshot_id,
        hypothesis=hypothesis, start_index=600, window_sessions=260,
        generation_id=generation_id, lineage_key="c-vol", seed=1,
    )  # fmt: skip

    gates = load_gates(GATES_PATH)
    real_results = evaluate_generation(
        services, generation_id, gates, champion=champion, policy=policy, actor=HUMAN
    )
    real = next(r for r in real_results if r["trial_id"] == trial_id)
    # EL-034: with `risk_violations` now scoped to genuinely unauthorized executions (never
    # triggered by rank-chasing alone), the real pipeline reaches guardrails on its own merits and
    # rejects this trial for exactly the deterioration this scenario is about.
    assert real["verdict"] == "REJECTED" and "max_turnover_ratio" in real["failed_gates"]

    isolated = compute(
        data_kind=DataKind.SYNTHETIC,
        champion_base=result.champion_base,
        challenger_base=result.challenger_base,
        champion_stress=result.champion_stress,
        challenger_stress=result.challenger_stress,
        oos_years=260 / 248,
        matured_decisions=result.matured_decisions,
        leakage_findings=0,
        risk_violations=0,
        reproduced=True,
        confidence=0.95,
        seed=1,
    )
    # The attractive part of the claim: a real, large point estimate, comfortably past the gate's
    # own materiality bar.
    assert isolated.excess_return_pct >= gates.improvement.min_point_estimate_pct
    # The deterioration: real turnover roughly doubling or more against the champion's own,
    # breaching the guardrail the champion never approached.
    assert isolated.turnover_ratio > gates.guardrails.max_turnover_ratio

    from trader.validation.gates import evaluate as gate_evaluate

    verdict, failed = gate_evaluate(isolated, gates)
    assert verdict == "REJECTED"
    assert "max_turnover_ratio" in failed


# ---------------------------------------------------------------------------------------------
# C-LUCKY
# ---------------------------------------------------------------------------------------------
#
# Calibration record (see docs/C_LUCKY_CALIBRATION.md for the full exploration log, preserved
# separately from this locked fixture, including an earlier attempt -- 20 real windows at one
# config -- abandoned because the per-generation duplicate-hypothesis guard, correctly, refuses to
# register the identical challenger config twice in one generation: this architecture's intended
# multiple-testing scenario is many DIFFERENT candidate configs judged against ONE shared window,
# which is also what `run_generation` itself registers in a single call). Single-field parameter
# sweeps on one fixed window (seed 5/20, several windows) never produced a nominally significant
# trial across ~150 genuinely distinct real backtests -- too smooth/autocorrelated a response for
# that search to find a fluke. Widening the search to the seed/window already found informative in
# an earlier attempt (seed=200, `start_index=880`) and re-running the full 36-variant single-field
# sweep there found two genuinely nominally significant configs on the first attempt:
# `target_weight=0.12` (p=0.0296) and `target_weight=0.14` (p=0.0415), both one or two real steps
# of `researcher._STEP` away from the champion's own 0.10 -- never a planted edge. 20 of those 36
# real, genuinely distinct configs (including both nominal hits, the two closest near-misses, and
# spread across all four `StrategyConfig` fields `researcher.propose` is allowed to touch) are
# frozen as the locked family below. Nothing here is re-randomized or re-searched; a change to
# these numbers would be new exploration, logged in the calibration doc, not a silent edit here.


def _independent_holm_rejections(
    p_values: dict[str, float], *, family_size: int, alpha: float = 0.05
) -> set[str]:
    """A from-scratch Holm step-down, written without importing or consulting
    `trader.validation.protocol.holm_rejections`, to cross-check that module's own result rather
    than just re-running it. Textbook definition: sort p-values ascending; walk them in order,
    rejecting (declaring significant) while p_(k) <= alpha / (family_size - k), stopping at the
    first one that fails that bound."""
    ordered = sorted(p_values.items(), key=lambda kv: (kv[1], kv[0]))
    rejected = set()
    for k, (name, p) in enumerate(ordered):
        if p <= alpha / (family_size - k):
            rejected.add(name)
        else:
            break
    return rejected


# The 20 frozen candidates: (field, value, calibration p-value) from docs/C_LUCKY_CALIBRATION.md's
# single-window sweep against seed=200's `start_index=880`. Both nominal hits (< 0.05) are
# included, along with the two closest near-misses and a spread across every field
# `researcher.propose` is allowed to touch.
_C_LUCKY_FAMILY: tuple[tuple[str, float], ...] = (
    ("target_weight", 0.12),  # p=0.0296 -- nominally significant
    ("target_weight", 0.14),  # p=0.0415 -- nominally significant
    ("target_weight", 0.16),  # p=0.0729
    ("target_weight", 0.18),  # p=0.0729
    ("target_weight", 0.20),  # p=0.0729
    ("target_weight", 0.02),  # p=0.7690
    ("target_weight", 0.04),  # p=0.7792
    ("target_weight", 0.06),  # p=0.7994
    ("target_weight", 0.08),  # p=0.7599
    ("max_names", 6),  # p=0.0875
    ("max_names", 2),  # p=0.1880
    ("max_names", 4),  # p=0.2818
    ("max_names", 8),  # p=0.4408
    ("max_names", 12),  # p=0.6765
    ("max_names", 14),  # p=0.6765
    ("max_names", 16),  # p=0.6765
    ("hold_rank", 10),  # p=0.2390
    ("hold_rank", 5),  # p=0.6168
    ("hold_rank", 15),  # p=1.0
    ("max_vol", 0.5),  # p=1.0
)


def test_c_lucky_holm_correction_blocks_a_nominally_significant_near_null_candidate(tmp_path):
    locked_dir = tmp_path / "locked"
    locked_dir.mkdir()
    locked_services = Services(locked_dir)
    locked_snapshot_id, _ = locked_services.ingest(SyntheticProvider(seed=200, n_sessions=1800))
    locked_paper = PaperService(locked_services)
    locked_champion = StrategyConfig()
    locked_policy = load_policy()
    locked_run_id = locked_paper.create_run(
        locked_snapshot_id, HUMAN, strategy=locked_champion, policy=locked_policy, start_index=252
    )
    locked_paper.advance(locked_run_id, 100, HUMAN)

    generation_id = "gen-c-lucky"
    trials: dict[str, dict] = {}
    for field, value in _C_LUCKY_FAMILY:
        hypothesis = researcher.Hypothesis(
            weakness=f"c-lucky demo: a real, near-null {field} variant on one shared window",
            evidence=(),
            field=field,
            old_value=getattr(locked_champion, field),
            new_value=value,
            expected_improvement="none genuinely planted; a handful will look significant by chance",
            risks="none beyond the step itself",
            experiment_criteria="demo",
        )
        trial_id, result = _register_and_run(
            locked_services, locked_paper, locked_champion, locked_policy, locked_snapshot_id,
            hypothesis=hypothesis, start_index=880, window_sessions=260,
            generation_id=generation_id, lineage_key="c-lucky", seed=1,
        )  # fmt: skip
        trials[trial_id] = {"field": field, "value": value, "result": result}

    gates = load_gates(GATES_PATH)
    real_results = evaluate_generation(
        locked_services, generation_id, gates, champion=locked_champion, policy=locked_policy, actor=HUMAN
    )
    assert len(real_results) == 20
    # Every trial's provenance is genuinely clean: real registration, a real backtest per window,
    # re-derived independently rather than assumed -- the repair this scenario specifically asked for.
    for r in real_results:
        assert r["integrity_reasons"] == [], r
    # None of them is PASSED -- EL-034's `risk_violations` no longer counts the champion's own
    # passive drift (only genuinely unauthorized, risk-increasing executions), so this is no longer
    # overdetermined the way it was before that fix; whatever REJECTED or INCONCLUSIVE trials occur
    # below occur for their own real reasons, not a risk-metric saturation masking everything else.
    assert all(r["verdict"] != "PASSED" for r in real_results)

    # Isolating Holm's own mechanism on these same, real per-window ArmResults: compute each
    # trial's raw one-sided p-value exactly as `evaluate_generation` does, then cross-check the
    # Holm adjustment with a second, independently written implementation.
    from trader.validation.metrics import trial_p_value
    from trader.validation.protocol import holm_rejections

    p_values = {
        trial_id: trial_p_value(info["result"].challenger_base, info["result"].champion_base, seed=1)
        for trial_id, info in trials.items()
    }
    nominal_hits = {name: p for name, p in p_values.items() if p < 0.05}
    assert nominal_hits, "the calibrated fixture must contain at least one nominally significant window"

    project_rejections = holm_rejections(p_values, family_size=20, alpha=0.05)
    independent_rejections = _independent_holm_rejections(p_values, family_size=20, alpha=0.05)
    assert project_rejections == independent_rejections  # the two implementations agree

    # The whole point: every nominally significant window is still denied by Holm's correction.
    assert project_rejections == set()
    for name in nominal_hits:
        assert name not in project_rejections

    # This locked family's own nominal hits (p=0.0296, p=0.0415) also fall short of the gate's own
    # min_point_estimate_pct materiality bar on their raw point estimate -- real and statistically
    # significant, but not economically material at the same time, so the real pipeline's verdict
    # for them is "min_point_estimate_pct", independent of Holm. A real, un-planted trial that
    # clears every other gate and is denied specifically by Holm's own correction needs its own,
    # separately calibrated family: see
    # `test_c_lucky_holm_correction_blocks_an_otherwise_passing_candidate` below, and
    # docs/C_LUCKY_CALIBRATION.md's "Attempt 6".


# docs/C_LUCKY_CALIBRATION.md's "Attempt 6": a second window on the same seed=200 dataset where a
# real, un-planted single-field step clears every gate (evidence, guardrails, improvement) on its
# own nominal merits -- confirmed directly against `trader.validation.gates.evaluate` with
# `confidence=0.95` (the fixed, non-rank-adjusted level `evaluate_generation` actually uses), not
# assumed from the p-value alone. `target_weight=0.14` and `0.16` both independently clear it
# (p=0.0214/excess=2.038%/lower_bound=0.461 and p=0.0229/excess=2.081%/lower_bound=0.455
# respectively); `0.18`/`0.20` reproduce `0.16` identically (the champion's own `max_names`/cash
# bounds saturate further weight increases on this window) and are omitted to avoid a redundant
# duplicate-valued entry. The rest of the 20-member family spans the other three fields
# `researcher.propose` is allowed to touch, each swept at this same window and none anywhere near
# nominal significance (full sweep in docs/C_LUCKY_CALIBRATION.md).
_C_LUCKY_PASSING_FAMILY: tuple[tuple[str, float], ...] = (
    ("target_weight", 0.14),  # p=0.0214, excess=2.038% -- PASSED on its own nominal merits
    ("target_weight", 0.16),  # p=0.0229, excess=2.081% -- PASSED on its own nominal merits
    ("target_weight", 0.12),  # p=0.0380, excess=1.217% -- nominal hit, short of materiality
    ("target_weight", 0.08),  # p=0.8878
    ("target_weight", 0.06),  # p=0.9917
    ("target_weight", 0.04),  # p=0.9966
    ("target_weight", 0.02),  # p=0.9975
    ("max_names", 8),  # p=0.2821
    ("max_names", 12),  # p=0.1052
    ("max_names", 6),  # p=0.6731
    ("max_names", 4),  # p=0.9920
    ("max_names", 2),  # p=0.9916
    ("hold_rank", 10),  # p=0.8378
    ("hold_rank", 5),  # p=0.9291
    ("hold_rank", 15),  # p=1.0 (no behavioural difference from the champion on this window)
    ("max_vol", 0.35),  # p=1.0 (not binding on this instrument set)
    ("max_vol", 0.45),  # p=1.0
    ("max_vol", 0.55),  # p=1.0
    ("max_vol", 0.65),  # p=1.0
    ("max_vol", 0.85),  # p=1.0
)


def test_c_lucky_holm_correction_blocks_an_otherwise_passing_candidate(tmp_path):
    """Strengthens `test_c_lucky_holm_correction_blocks_a_nominally_significant_near_null_candidate`
    above (preserved unchanged as a regression test of its own locked family): that fixture's two
    nominal hits both independently fall short of the gate's own materiality bar, so Holm's
    correction was never actually exercised against a trial the real pipeline would otherwise have
    read PASSED. This fixture's `target_weight=0.14`/`0.16` genuinely clear every other gate
    (evidence, guardrails, improvement) through the real, unmodified pipeline -- not an isolated
    statistical function -- and are still correctly denied, specifically by Holm's own multiplicity
    correction over the sealed 20-trial family, never by relaxing a threshold or risk limit."""
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=200, n_sessions=1800))
    paper = PaperService(services)
    champion = StrategyConfig()
    policy = load_policy()
    generation_id = "gen-c-lucky-passing"
    trials: dict[str, dict] = {}
    for field, value in _C_LUCKY_PASSING_FAMILY:
        hypothesis = researcher.Hypothesis(
            weakness=f"c-lucky passing-candidate family: a real, near-null {field} variant on a "
            "second calibrated window",
            evidence=(),
            field=field,
            old_value=getattr(champion, field),
            new_value=value,
            expected_improvement="none genuinely planted; real gate-clearing attributable to chance",
            risks="none beyond the step itself",
            experiment_criteria="docs/C_LUCKY_CALIBRATION.md's Attempt 6",
        )
        trial_id, result = _register_and_run(
            services, paper, champion, policy, snapshot_id,
            hypothesis=hypothesis, start_index=580, window_sessions=260,
            generation_id=generation_id, lineage_key="c-lucky-passing", seed=1,
        )  # fmt: skip
        trials[trial_id] = {"field": field, "value": value, "result": result}

    gates = load_gates(GATES_PATH)
    real_results = evaluate_generation(
        services, generation_id, gates, champion=champion, policy=policy, actor=HUMAN
    )
    assert len(real_results) == 20
    for r in real_results:
        assert r["integrity_reasons"] == [], r
    # The property this fixture exists to prove: nothing here is ever a false PASSED, even though
    # two of its members genuinely clear every gate except Holm's own correction.
    assert all(r["verdict"] != "PASSED" for r in real_results)

    from trader.validation.metrics import trial_p_value
    from trader.validation.protocol import holm_rejections

    p_values = {
        trial_id: trial_p_value(info["result"].challenger_base, info["result"].champion_base, seed=1)
        for trial_id, info in trials.items()
    }
    nominal_hits = {name: p for name, p in p_values.items() if p < 0.05}
    assert len(nominal_hits) >= 2, "expected at least the two calibrated target_weight hits"

    project_rejections = holm_rejections(p_values, family_size=20, alpha=0.05)
    independent_rejections = _independent_holm_rejections(p_values, family_size=20, alpha=0.05)
    assert project_rejections == independent_rejections  # the two implementations agree
    assert project_rejections == set()  # none survive Holm's correction over this family

    by_trial = {r["trial_id"]: r for r in real_results}
    winners = [
        trial_id
        for trial_id, info in trials.items()
        if info["field"] == "target_weight" and info["value"] in (0.14, 0.16)
    ]
    assert len(winners) == 2
    for trial_id in winners:
        real = by_trial[trial_id]
        # The real, otherwise-eligible nominal hit: Holm's own step-down (`holm_rejected=False`
        # means this trial did not survive the correction) blocks it specifically, reported as
        # "multiplicity_correction" and nothing else -- not folded into any other gate, and not
        # because of an unrelated integrity or risk failure.
        assert real["holm_rejected"] is False, real
        assert real["failed_gates"] == ["multiplicity_correction"], real
        assert real["raw_p_value"] == p_values[trial_id]
        assert trial_id in nominal_hits
