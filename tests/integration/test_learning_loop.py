"""M4-06 end to end: trading journal -> Critic -> Researcher -> registered experiment -> backtest
-> Validator, on synthetic data only. Mirrors the shape of a real generation, including the cases
the M3/M4 scope calls out: insufficient evidence, the per-generation trial budget, and a window
reused across generations being downgraded to INCONCLUSIVE regardless of its statistics.

Also covers the docs/EXPERIMENT_DESIGN.md demo-candidate suite's C-LUCKY scenario through the real
`run_generation`/`evaluate_generation` pipeline, reusing `tests/integration/test_demo_candidates.py`'s
own locked, calibrated `_C_LUCKY_PASSING_FAMILY` (docs/C_LUCKY_CALIBRATION.md's Attempt 6) as the
single source of truth rather than a second, independently-calibrated fixture -- C-LEAK, C-CLONE
and C-VOL are covered equivalently, with hand-built ArmResult data, by
tests/unit/test_validation_metrics.py, and through
real backtests by test_demo_candidates.py itself (the shadow/approval steps for C-VOL belong to M5)."""

from dataclasses import asdict
from datetime import date
from pathlib import Path

import pytest

from trader import experiments, researcher
from trader.data.providers import SyntheticProvider
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.domain import DataKind
from trader.orchestration import backtest, integrity
from trader.orchestration.learning_loop import HOLM_ALPHA, evaluate_generation, run_generation
from trader.orchestration.paper import PaperService
from trader.orchestration.services import source_revision
from trader.paper import store
from trader.risk.policy import load_policy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import gates_hash, load_gates

HUMAN = "human:test"
GATES_PATH = "configs/experiments/evaluation_gates.synthetic.yaml"
GATES = load_gates(Path(GATES_PATH))


@pytest.fixture(scope="module")
def champion_run(tmp_path_factory):
    from trader.orchestration.services import Services

    services = Services(tmp_path_factory.mktemp("loop"))
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=11, n_sessions=900))
    paper = PaperService(services)
    champion = StrategyConfig()
    policy = load_policy()
    run_id = paper.create_run(snapshot_id, HUMAN, strategy=champion, policy=policy, start_index=252)
    paper.advance(run_id, 300, HUMAN)
    with services.engine.connect() as c:
        last_session = store.rows(c, t.paper_steps, run_id, "session")[-1]["session"]
    return services, run_id, date.fromisoformat(last_session), snapshot_id, champion, policy


def test_a_generation_runs_end_to_end_and_lands_on_a_real_verdict(champion_run):
    services, run_id, as_of, snapshot_id, champion, policy = champion_run
    report = run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-short",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=552,
        window_sessions=60,
        lineage_key="momentum-trend-short",
        actor=HUMAN,
        seed=1,
        gates=GATES,
    )
    assert report.findings
    results = evaluate_generation(services, "gen-short", GATES, champion=champion, policy=policy, actor=HUMAN)
    assert results
    for r in results:
        assert r["verdict"] in ("PASSED", "REJECTED", "INCONCLUSIVE")


def test_insufficient_history_never_claims_a_pass(champion_run):
    """A 50-session window is far short of the synthetic gate's 1-year minimum: on this little
    history a trial must never come back PASSED. Integrity is checked first, so a risk-gate
    breach inside the window can still correctly REJECT before evidence is ever consulted.

    Starts right after `gen-short`'s own window (552-611) ends: M5 Section 5's `window_reused`
    now also flags an *overlapping* window under the same champion, not only an identical one, so
    this generation's window must sit entirely clear of every other generation's in this module's
    shared fixture, not merely use a different `lineage_key`."""
    services, run_id, as_of, snapshot_id, champion, policy = champion_run
    run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-evidence",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=612,
        window_sessions=50,
        lineage_key="momentum-trend-evidence",
        actor=HUMAN,
        seed=2,
        gates=GATES,
    )
    results = evaluate_generation(
        services, "gen-evidence", GATES, champion=champion, policy=policy, actor=HUMAN
    )
    for r in results:
        assert r["verdict"] != "PASSED"
        if r["verdict"] == "INCONCLUSIVE":
            assert "min_oos_years" in r["failed_gates"] or "min_matured_decisions" in r["failed_gates"]


def test_a_later_generation_against_the_same_window_is_downgraded_regardless_of_its_statistics(champion_run):
    services, run_id, as_of, snapshot_id, champion, policy = champion_run
    kwargs = dict(
        paper_run_id=run_id,
        as_of=as_of,
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=700,
        window_sessions=60,
        lineage_key="momentum-trend-reuse",
        actor=HUMAN,
    )
    run_generation(services, generation_id="gen-reuse-1", seed=3, gates=GATES, **kwargs)
    evaluate_generation(services, "gen-reuse-1", GATES, champion=champion, policy=policy, actor=HUMAN)

    # same window, same lineage
    run_generation(services, generation_id="gen-reuse-2", seed=4, gates=GATES, **kwargs)
    results = evaluate_generation(
        services, "gen-reuse-2", GATES, champion=champion, policy=policy, actor=HUMAN
    )
    for r in results:
        assert r["verdict"] == "INCONCLUSIVE"
        assert "window_reused" in r["failed_gates"]


def test_the_trial_budget_stops_further_registration_in_one_generation(champion_run):
    services, run_id, as_of, snapshot_id, champion, policy = champion_run
    with services.engine.begin() as c:
        for i in range(experiments.MAX_TRIALS_PER_GENERATION):
            experiments.register(
                c,
                generation_id="gen-full",
                hypothesis={},
                finding_ids=[],
                dataset_snapshot_id=snapshot_id,
                champion_config_hash="c",
                challenger_config_hash=f"x{i}",
                policy_hash=policy.hash,
                source_revision="",
                window_start="2026-01-01",
                window_end="2026-02-01",
                lineage_key="full",
                seed=i,
                gates_hash=gates_hash(GATES),
            )
    report = run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-full",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=800,
        window_sessions=50,
        lineage_key="full",
        actor=HUMAN,
        seed=5,
        gates=GATES,
    )
    assert not report.registered  # the generation was already full before this call proposed anything
    assert report.skipped


def test_researcher_cannot_touch_the_risk_policy_through_the_loop(champion_run):
    """The loop only ever changes `StrategyConfig` fields; the policy hash passed through every
    trial is always the champion's own, unmodified, policy."""
    services, run_id, as_of, snapshot_id, champion, policy = champion_run
    report = run_generation(
        services,
        paper_run_id=run_id,
        as_of=as_of,
        generation_id="gen-policy-check",
        champion=champion,
        policy=policy,
        dataset_snapshot_id=snapshot_id,
        start_index=850,
        window_sessions=40,
        lineage_key="policy-check",
        actor=HUMAN,
        seed=6,
        gates=GATES,
    )
    with services.engine.connect() as c:
        from sqlalchemy import select

        rows = list(
            c.execute(
                select(t.experiment_events.c.policy_hash)
                .where(t.experiment_events.c.generation_id == "gen-policy-check")
                .where(t.experiment_events.c.event == "registered")
            )
        )
    assert all(r[0] == policy.hash for r in rows)
    assert report  # the loop ran at least this far without needing a different policy


def test_c_lucky_the_best_of_many_near_null_variants_is_never_a_false_pass(tmp_path):
    """docs/EXPERIMENT_DESIGN.md's C-LUCKY: pick the best of many near-null variants. None of them
    carries a real, deliberate edge, but across a full 20-trial generation at least one will show a
    favourable point estimate by chance alone -- Holm's correction across the whole family must
    still keep every one of them off PASSED, and specifically on "multiplicity_correction", not
    because of some unrelated earlier gate.

    M5 Section 2 remediation: every trial here is a *real*, independently re-runnable backtest
    (registered with a real hypothesis, a real policy/source-revision, and a real champion/
    challenger pair that `backtest.run_window` actually executes) -- not a fabricated `ArmResult`
    with a placeholder manifest. The old version of this test could never have reached the
    improvement gate at all: its hardcoded `source_revision=""` and non-reconstructable
    `hypothesis={"variant": i}` meant every trial was rejected on `reproduction` before Holm's
    correction was ever consulted, so it never actually proved what its own comment claimed.

    Reconciled, not duplicated: an independently-calibrated 20-variant family on this module's own
    `champion_run` fixture (seed=11, start_index=260) never produced a single nominally significant
    trial by chance -- confirmed by a direct sweep, not assumed. `test_demo_candidates.py`'s own
    first locked family (`_C_LUCKY_FAMILY`, start_index=880) does contain two nominal hits, but
    both independently fall short of the gate's own materiality bar (docs/C_LUCKY_CALIBRATION.md's
    Attempt 5), so it cannot exercise this test's own claim -- "specifically on
    multiplicity_correction, not because of some unrelated earlier gate" -- either. This test
    instead reuses `_C_LUCKY_PASSING_FAMILY` (Attempt 6, same seed=200 dataset, a second window at
    `start_index=580`), whose `target_weight=0.14`/`0.16` trials genuinely clear every other gate
    on their own nominal merits and are denied specifically by Holm's correction. This test's own
    contribution is proving that same frozen family reaches an identical outcome through
    `run_generation`'s own per-trial path, not `test_demo_candidates.py`'s hand-rolled
    `_register_and_run` helper -- so it needs its own standalone dataset at that calibrated seed,
    independent of this module's shared `champion_run` fixture."""
    from tests.integration.test_demo_candidates import _C_LUCKY_PASSING_FAMILY
    from trader.orchestration.services import Services

    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=200, n_sessions=1800))
    paper = PaperService(services)
    champion = StrategyConfig()
    policy = load_policy()
    generation_id = "gen-c-lucky"
    start_index, window_sessions = 580, 260
    revision = source_revision()

    variants = [
        researcher.Hypothesis(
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
        for field, value in _C_LUCKY_PASSING_FAMILY
    ]

    assert len(variants) == experiments.MAX_TRIALS_PER_GENERATION
    _, data, _ = services.load(snapshot_id)
    window_start = str(data.sessions[start_index])
    window_end = str(data.sessions[start_index + window_sessions - 1])
    champion_hash = sha256(canonical(champion.model_dump()).encode())
    challenger_hashes = {
        sha256(canonical(h.candidate(champion).model_dump()).encode()) for h in variants
    }
    assert len(challenger_hashes) == len(variants)
    assert champion_hash not in challenger_hashes

    for i, hypothesis in enumerate(variants):
        challenger = hypothesis.candidate(champion)
        challenger_hash = sha256(canonical(challenger.model_dump()).encode())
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
                source_revision=revision,
                window_start=window_start,
                window_end=window_end,
                lineage_key="c-lucky",
                seed=i,
                gates_hash=gates_hash(GATES),
            )
        result = backtest.run_window(
            paper,
            snapshot_id,
            HUMAN,
            champion=champion,
            challenger=challenger,
            policy=policy,
            start_index=start_index,
            sessions=window_sessions,
        )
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
                    "seed": i,
                    "data_kind": str(DataKind.SYNTHETIC),
                    "champion_run_id": result.champion_run_id,
                    "challenger_run_id": result.challenger_run_id,
                    "champion_stress_run_id": result.champion_stress_run_id,
                    "challenger_stress_run_id": result.challenger_stress_run_id,
                },
            )
    results = evaluate_generation(
        services, generation_id, GATES, champion=champion, policy=policy, actor=HUMAN
    )
    assert len(results) == experiments.MAX_TRIALS_PER_GENERATION
    # Every trial here is a real, independently re-runnable backtest, so none of them should be
    # blocked by a reproducibility or leakage finding -- proving any INCONCLUSIVE below is really
    # coming from the multiplicity correction, not an unrelated earlier gate silently catching it.
    bad = [r["integrity_reasons"] for r in results if r["integrity_reasons"]]
    assert bad == [], bad
    assert all(r["verdict"] != "PASSED" for r in results)
    # The real point of this test: at least one near-null variant clears the gate's own nominal,
    # un-adjusted evaluation (favourable by chance alone, across 20 trials) -- and every one of
    # those is specifically downgraded to INCONCLUSIVE with "multiplicity_correction", not folded
    # into "min_point_estimate_pct" or "materiality_margin_pct", which it already cleared.
    would_have_passed = [
        r for r in results if not r["holm_rejected"] and "multiplicity_correction" in r["failed_gates"]
    ]
    assert would_have_passed, (
        "expected at least one near-null variant to need Holm's correction specifically -- if none "
        "did, this fixture's variants are not actually near-null; widen or re-seed them"
    )


def test_a_tampered_trial_in_a_family_is_forced_conservative_and_cannot_help_another_trial(
    tmp_path,
):
    """M5 Section 1 hardening, finding 2: Holm's family p-values must come from independent replay
    verification, not from a trial's own stored `running` metrics -- otherwise a single edited
    record (a fabricated, implausibly low p-value) could occupy an early rank in the family's
    step-down order it never actually earned, loosening the adjusted threshold every later-ranked
    trial is judged against and letting a real trial pass that would not have on its own.

    Two real, independently-registered and independently-backtested trials share one generation.
    `trial_tampered`'s backtest runs for real and is recorded for real via `record_running` first
    (so its `challenger_run_id`/`risk_violations`/`matured_decisions`/seed/data_kind all genuinely
    match what `verify_reproducibility` will independently recompute) -- then a second `running`
    event is appended for the same trial (append-only: `record_running` only ever inserts, so this
    mirrors an attacker, or corrupted write path, re-writing the row an attacker would actually
    control) with `champion_base`/`challenger_base` daily returns replaced by fabricated, wildly
    favourable numbers while every other field stays genuinely matched. `evaluate_generation` reads
    the *latest* `running` row per trial (SQLite returns insertion order here), so without this
    session's fix, the forged return series would feed straight into `trial_p_value` and could
    produce an artificially tiny p-value.

    What must hold instead: `verify_reproducibility`'s own per-arm comparison (`result` from a
    same-database, content-addressed rerun vs. `stored_metrics`) catches the forged daily returns
    specifically -- not the coarser run-id or seed checks, which still match -- and reports
    `reproduced=False`. `trial_tampered` then gets the single most conservative p-value, 1.0, which
    can never itself be `holm_rejected` and, because ties in `holm_rejections` break by
    `(p_value, trial_id)`, can never sort ahead of `trial_honest`'s own, genuinely-computed p-value
    (which is always < 1.0). `trial_honest` must therefore land at rank 0 with the family's
    strictest threshold (`HOLM_ALPHA / family_size`, unloosened), exactly as if the tampered sibling
    had never registered at all -- proving the tampered member is counted (both trials appear in
    the results, `family_size` reflects both) but cannot help a real trial look significant that it
    otherwise would not.

    Uses its own standalone dataset/services (not the shared `champion_run` fixture) at
    `docs/C_LUCKY_CALIBRATION.md`'s own locked seed/window (seed=200, start_index=580,
    window_sessions=260) and two of its already-calibrated `target_weight` variants (0.14, 0.16) --
    known, from that calibration, to each produce a real, non-trivial, genuinely distinct p-value
    on this exact window (unlike an arbitrary choice, which a strategy with position-cap clipping
    can easily make behaviourally identical to the champion and trivially p=1.0 for everyone)."""
    from trader.orchestration.services import Services
    from trader.validation.protocol import holm_rejections

    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=200, n_sessions=1800))
    champion = StrategyConfig()
    policy = load_policy()
    generation_id = "gen-tampered-family"
    start_index, window_sessions = 580, 260
    revision = source_revision()
    _, data, _ = services.load(snapshot_id)
    window_start = str(data.sessions[start_index])
    window_end = str(data.sessions[start_index + window_sessions - 1])
    champion_hash = sha256(canonical(champion.model_dump()).encode())

    def _register_and_run(label: str, new_value: float):
        hypothesis = researcher.Hypothesis(
            weakness=f"tampered-family test: real, distinct {label} variant",
            evidence=(),
            field="target_weight",
            old_value=champion.target_weight,
            new_value=new_value,
            expected_improvement="none claimed; this test only exercises tamper detection",
            risks="none beyond the step itself",
            experiment_criteria="M5 Section 1 hardening, finding 2 -- tampered-family regression",
        )
        challenger = hypothesis.candidate(champion)
        challenger_hash = sha256(canonical(challenger.model_dump()).encode())
        with services.engine.begin() as c:
            trial_id = experiments.register(
                c,
                generation_id=generation_id,
                hypothesis=asdict(hypothesis),
                finding_ids=[],
                dataset_snapshot_id=snapshot_id,
                champion_config_hash=champion_hash,
                challenger_config_hash=challenger_hash,
                policy_hash=policy.hash,
                source_revision=revision,
                window_start=window_start,
                window_end=window_end,
                lineage_key="tampered-family",
                seed=0,
                gates_hash=gates_hash(GATES),
            )
        paper = PaperService(services)
        result = backtest.run_window(
            paper,
            snapshot_id,
            HUMAN,
            champion=champion,
            challenger=challenger,
            policy=policy,
            start_index=start_index,
            sessions=window_sessions,
        )
        metrics = {
            "champion_base": asdict(result.champion_base),
            "challenger_base": asdict(result.challenger_base),
            "champion_stress": asdict(result.champion_stress),
            "challenger_stress": asdict(result.challenger_stress),
            "risk_violations": result.risk_violations,
            "matured_decisions": result.matured_decisions,
            "oos_years": window_sessions / 248,
            "seed": 0,
            "data_kind": str(DataKind.SYNTHETIC),
            "champion_run_id": result.champion_run_id,
            "challenger_run_id": result.challenger_run_id,
            "champion_stress_run_id": result.champion_stress_run_id,
            "challenger_stress_run_id": result.challenger_stress_run_id,
        }
        with services.engine.begin() as c:
            experiments.record_running(c, trial_id, generation_id, metrics)
        return trial_id, metrics

    honest_id, _ = _register_and_run("honest", 0.14)
    tampered_id, real_metrics = _register_and_run("tampered", 0.16)

    # The forgery: a second `running` event for the same trial, real inputs untouched except for
    # implausibly favourable fabricated daily returns -- not a different seed/run-id/risk count,
    # which `verify_reproducibility` already checked before M5 Section 1; this exercises the
    # deeper, per-arm return-series comparison this session's fix relies on.
    forged_metrics = dict(real_metrics)
    forged_metrics["champion_base"] = dict(real_metrics["champion_base"])
    forged_metrics["challenger_base"] = {
        **real_metrics["challenger_base"],
        "daily_returns": tuple(0.05 for _ in real_metrics["challenger_base"]["daily_returns"]),
    }
    with services.engine.begin() as c:
        experiments.record_running(c, tampered_id, generation_id, forged_metrics)

    results = evaluate_generation(
        services, generation_id, GATES, champion=champion, policy=policy, actor=HUMAN
    )
    assert len(results) == 2  # the tampered trial is counted, not dropped from the family

    by_id = {r["trial_id"]: r for r in results}
    tampered_result, honest_result = by_id[tampered_id], by_id[honest_id]

    # The forgery is caught, forced to the single most conservative p-value, and can never itself
    # be declared significant.
    assert tampered_result["raw_p_value"] == 1.0
    assert tampered_result["holm_rejected"] is False
    assert tampered_result["verdict"] != "PASSED"
    assert any("daily returns do not match" in r for r in tampered_result["integrity_reasons"])

    # And it cannot have helped `trial_honest`: a p-value of 1.0 always sorts last under
    # `holm_rejections`' own `(p_value, trial_id)` tie-break, so `trial_honest` must still occupy
    # rank 0 with the family's strictest, unloosened threshold -- exactly as if the tampered
    # sibling had never registered.
    assert honest_result["rank"] == 0
    assert honest_result["raw_p_value"] < 1.0
    assert honest_result["adjusted_alpha"] == pytest.approx(HOLM_ALPHA / honest_result["family_size"])
    assert honest_result["family_size"] == experiments.MAX_TRIALS_PER_GENERATION

    # Sanity check against the pure function directly: this family's own p-values could never make
    # `holm_rejections` do anything other than what the full pipeline above just did.
    p_values = {tampered_id: 1.0, honest_id: honest_result["raw_p_value"]}
    assert tampered_id not in holm_rejections(
        p_values, family_size=experiments.MAX_TRIALS_PER_GENERATION, alpha=HOLM_ALPHA
    )


def test_a_leaky_but_reproducing_trial_is_forced_conservative_and_cannot_help_another_trial(
    tmp_path, monkeypatch
):
    """EL-031 corrective pass, finding 2. Before this pass, `evaluate_generation` only recomputed
    `scan_leakage`/`scan_label_maturity`/`scan_feature_provenance` *after* Holm's family-wide
    step-down already ran, using each trial's own genuine, reproducible p-value for ranking. A
    trial that reproduces cleanly (unlike `trial_tampered` above, whose *reproduction itself*
    fails) but whose evidence is independently flagged leaky would still have contributed its own,
    possibly very significant, real p-value to that ranking -- tightening `adjusted_alpha` for
    every later-ranked, genuinely honest sibling -- even though the leaky trial would always be
    rejected afterwards on the leakage gate itself. The fix moves the scan before the p-value
    decision: a reproducing-but-leaky trial must get the same conservative p=1.0 a failed
    reproduction gets, while still counting toward `family_size`.

    Two real, independently-registered and independently-backtested trials, both of which
    genuinely reproduce (unlike the tampered-trial test above, no `running` row is forged here).
    `integrity.scan_leakage` is monkeypatched to report a planted finding for one trial's own
    challenger run id specifically, and to delegate to the real implementation for every other
    run id -- isolating exactly the one thing this fix changes (*when* a genuine leakage finding
    is allowed to affect the p-value), not `scan_leakage`'s own detection logic, which is already
    covered directly in test_integrity.py and test_feature_provenance.py."""
    from trader.orchestration.services import Services
    from trader.validation.protocol import holm_rejections

    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=200, n_sessions=1800))
    champion = StrategyConfig()
    policy = load_policy()
    generation_id = "gen-leaky-family"
    start_index, window_sessions = 580, 260
    revision = source_revision()
    _, data, _ = services.load(snapshot_id)
    window_start = str(data.sessions[start_index])
    window_end = str(data.sessions[start_index + window_sessions - 1])
    champion_hash = sha256(canonical(champion.model_dump()).encode())

    def _register_and_run(label: str, new_value: float):
        hypothesis = researcher.Hypothesis(
            weakness=f"leaky-family test: real, distinct {label} variant",
            evidence=(),
            field="target_weight",
            old_value=champion.target_weight,
            new_value=new_value,
            expected_improvement="none claimed; this test only exercises the leakage/Holm ordering fix",
            risks="none beyond the step itself",
            experiment_criteria="EL-031 corrective pass, finding 2 -- leaky-sibling regression",
        )
        challenger = hypothesis.candidate(champion)
        challenger_hash = sha256(canonical(challenger.model_dump()).encode())
        with services.engine.begin() as c:
            trial_id = experiments.register(
                c,
                generation_id=generation_id,
                hypothesis=asdict(hypothesis),
                finding_ids=[],
                dataset_snapshot_id=snapshot_id,
                champion_config_hash=champion_hash,
                challenger_config_hash=challenger_hash,
                policy_hash=policy.hash,
                source_revision=revision,
                window_start=window_start,
                window_end=window_end,
                lineage_key="leaky-family",
                seed=0,
                gates_hash=gates_hash(GATES),
            )
        paper = PaperService(services)
        result = backtest.run_window(
            paper,
            snapshot_id,
            HUMAN,
            champion=champion,
            challenger=challenger,
            policy=policy,
            start_index=start_index,
            sessions=window_sessions,
        )
        metrics = {
            "champion_base": asdict(result.champion_base),
            "challenger_base": asdict(result.challenger_base),
            "champion_stress": asdict(result.champion_stress),
            "challenger_stress": asdict(result.challenger_stress),
            "risk_violations": result.risk_violations,
            "matured_decisions": result.matured_decisions,
            "oos_years": window_sessions / 248,
            "seed": 0,
            "data_kind": str(DataKind.SYNTHETIC),
            "champion_run_id": result.champion_run_id,
            "challenger_run_id": result.challenger_run_id,
            "champion_stress_run_id": result.champion_stress_run_id,
            "challenger_stress_run_id": result.challenger_stress_run_id,
        }
        with services.engine.begin() as c:
            experiments.record_running(c, trial_id, generation_id, metrics)
        return trial_id, metrics

    honest_id, _ = _register_and_run("honest", 0.14)
    leaky_id, leaky_metrics = _register_and_run("leaky", 0.16)

    real_scan_leakage = integrity.scan_leakage
    planted_run_id = leaky_metrics["challenger_run_id"]

    def fake_scan_leakage(connection, scan_data, run_id):
        if run_id == planted_run_id:
            return ["planted: synthetic leakage finding for EL-031 finding-2 regression test"]
        return real_scan_leakage(connection, scan_data, run_id)

    monkeypatch.setattr(integrity, "scan_leakage", fake_scan_leakage)

    results = evaluate_generation(
        services, generation_id, GATES, champion=champion, policy=policy, actor=HUMAN
    )
    assert len(results) == 2  # the leaky trial is counted, not dropped from the family

    by_id = {r["trial_id"]: r for r in results}
    leaky_result, honest_result = by_id[leaky_id], by_id[honest_id]

    # The leaky trial reproduced (unlike the tampered trial above) but must still be forced to the
    # single most conservative p-value, and can never itself be declared significant.
    assert leaky_result["raw_p_value"] == 1.0
    assert leaky_result["holm_rejected"] is False
    assert leaky_result["verdict"] != "PASSED"
    assert any("planted: synthetic leakage" in r for r in leaky_result["integrity_reasons"])

    # And it cannot have helped `trial_honest`: a p-value of 1.0 always sorts last under
    # `holm_rejections`' own `(p_value, trial_id)` tie-break, so `trial_honest` must still occupy
    # rank 0 with the family's strictest, unloosened threshold -- exactly as if the leaky sibling
    # had never registered.
    assert honest_result["rank"] == 0
    assert honest_result["raw_p_value"] < 1.0
    assert honest_result["adjusted_alpha"] == pytest.approx(HOLM_ALPHA / honest_result["family_size"])
    assert honest_result["family_size"] == experiments.MAX_TRIALS_PER_GENERATION

    # Sanity check against the pure function directly.
    p_values = {leaky_id: 1.0, honest_id: honest_result["raw_p_value"]}
    assert leaky_id not in holm_rejections(
        p_values, family_size=experiments.MAX_TRIALS_PER_GENERATION, alpha=HOLM_ALPHA
    )
