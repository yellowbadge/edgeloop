"""M4-06: the learning loop.

Trading journal -> Critic -> Researcher -> registered experiment -> backtest -> Validator -> human
review queue. Two phases, so Holm's multiple-testing correction can see the whole generation before
any trial is judged:

- `run_generation` reviews the champion's own paper run, proposes bounded candidates, registers each
  as a trial against the *known* evaluation window (computed from the dataset calendar, before any
  result exists) -- respecting the per-generation budget and the holdout registry -- then backtests
  it against the champion at base and stress cost, and records the raw paired differences without
  yet deciding a verdict.
- `evaluate_generation` reads every trial registered in a generation, computes each one's one-sided
  p-value, applies the Holm step-down over the whole family (including anything abandoned along the
  way), and only then calls `trader.validation.gates.evaluate` with the Holm-adjusted confidence --
  downgrading to INCONCLUSIVE, regardless of the statistics, any trial whose window was already
  evaluated for this lineage.

Nothing here can promote a candidate: a verdict is a row, not an action, and `approved_by` is never
set by this module.
"""

from __future__ import annotations

import json
import math
import shutil
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, cast

from sqlalchemy import select

from trader import critic, experiments, researcher
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.domain import DataKind
from trader.errors import Conflict
from trader.orchestration import backtest, integrity
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services, source_revision
from trader.risk.policy import RiskPolicy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import Gates, Metrics, Verdict, evaluate, gates_hash
from trader.validation.metrics import ArmResult, compute, trial_p_value
from trader.validation.protocol import LABEL_END_SESSIONS, holm_rejections

HOLM_ALPHA = 0.05
_ARM_FIELDS = ("max_drawdown", "mean_nav_paise", "buy_notional_paise", "sell_notional_paise")
_VERDICT_MAP: dict[str, experiments.Verdict] = {
    "PASSED": "passed",
    "REJECTED": "rejected",
    "INCONCLUSIVE": "inconclusive",
}


def _arm(raw: dict[str, object]) -> ArmResult:
    return ArmResult(tuple(raw["daily_returns"]), **{k: raw[k] for k in _ARM_FIELDS})  # type: ignore[arg-type]


def _metrics_json(metrics: Metrics) -> dict[str, object]:
    row = asdict(metrics)
    row["data_kind"] = str(row["data_kind"])
    for key, value in row.items():
        if isinstance(value, float) and not math.isfinite(value):
            row[key] = None  # JSON has no NaN/Infinity; `gates.evaluate` already failed this closed
    return row


@dataclass(frozen=True)
class RegisteredTrial:
    trial_id: str
    hypothesis: researcher.Hypothesis


@dataclass(frozen=True)
class GenerationReport:
    generation_id: str
    paper_run_id: str
    findings: tuple[str, ...]
    registered: tuple[RegisteredTrial, ...]
    skipped: tuple[str, ...]  # reasons a proposed hypothesis was not registered


def run_generation(
    services: Services,
    *,
    paper_run_id: str,
    as_of: date,
    generation_id: str,
    champion: StrategyConfig,
    policy: RiskPolicy,
    gates: Gates,
    dataset_snapshot_id: str,
    start_index: int,
    window_sessions: int,
    lineage_key: str,
    actor: str,
    seed: int,
    data_kind: DataKind = DataKind.SYNTHETIC,
    max_candidates: int = 5,
) -> GenerationReport:
    paper = PaperService(services)
    _, data, _ = services.load(dataset_snapshot_id)
    if not 0 <= start_index < start_index + window_sessions <= len(data.sessions):
        raise ValueError("start_index/window_sessions fall outside this dataset's calendar")
    window_start_date = data.sessions[start_index]
    window_end_date = data.sessions[start_index + window_sessions - 1]
    window_start, window_end = str(window_start_date), str(window_end_date)
    # M5 Section 1: a generation's whole window must sit strictly after the Critic/tuning cutoff
    # that proposed its candidates, and its labels must already be matured -- checked once, for the
    # window, before anything is registered against it, not left to be caught (or missed) later.
    experiments.validate_window(
        as_of=as_of,
        window_start=window_start_date,
        window_end=window_end_date,
        calendar=list(data.sessions),
        label_end_sessions=LABEL_END_SESSIONS,
    )
    champion_hash = sha256(canonical(champion.model_dump()).encode())
    revision = source_revision()
    gates_hash_value = gates_hash(gates)

    with services.engine.begin() as c:
        findings = critic.review(c, paper_run_id, as_of)
        finding_ids = critic.persist(c, paper_run_id, as_of, findings)
        candidates = researcher.propose(findings, champion, max_candidates=max_candidates)

    registered: list[RegisteredTrial] = []
    skipped: list[str] = []
    for hypothesis in candidates:
        challenger = hypothesis.candidate(champion)
        challenger_hash = sha256(canonical(challenger.model_dump()).encode())
        resuming = False
        try:
            with services.engine.begin() as c:
                trial_id = experiments.register(
                    c,
                    generation_id=generation_id,
                    hypothesis=asdict(hypothesis),
                    finding_ids=list(hypothesis.evidence),
                    dataset_snapshot_id=dataset_snapshot_id,
                    champion_config_hash=champion_hash,
                    challenger_config_hash=challenger_hash,
                    policy_hash=policy.hash,
                    source_revision=revision,
                    window_start=window_start,
                    window_end=window_end,
                    lineage_key=lineage_key,
                    seed=seed,
                    gates_hash=gates_hash_value,
                )
        except experiments.GenerationBudgetExceeded as error:
            skipped.append(str(error))
            continue
        except experiments.DuplicateHypothesis as error:
            # M5 Section 1: a trial an earlier, interrupted call to this same function already
            # registered (same generation, same challenger config) is *resumed*, not dropped --
            # skipping it here would silently lose a real candidate every time a crashed run is
            # retried. If it already has a `running` row, the interrupted run got that far before
            # dying and there is nothing left to redo; report it as already registered.
            with services.engine.connect() as c:
                existing = experiments.find_registered(c, generation_id, challenger_hash)
                already_ran = existing is not None and experiments.has_running(c, existing)
            if existing is None:
                skipped.append(str(error))
                continue
            trial_id = existing
            if already_ran:
                registered.append(RegisteredTrial(trial_id, hypothesis))
                continue
            resuming = True

        result = backtest.run_window(
            paper,
            dataset_snapshot_id,
            actor,
            champion=champion,
            challenger=challenger,
            policy=policy,
            start_index=start_index,
            sessions=window_sessions,
        )
        diffs = [
            c - b
            for c, b in zip(
                result.challenger_base.daily_returns, result.champion_base.daily_returns, strict=True
            )
        ]
        with services.engine.begin() as c:
            experiments.record_running(
                c,
                trial_id,
                generation_id,
                {
                    "diffs": diffs,
                    "champion_base": asdict(result.champion_base),
                    "challenger_base": asdict(result.challenger_base),
                    "champion_stress": asdict(result.champion_stress),
                    "challenger_stress": asdict(result.challenger_stress),
                    "risk_violations": result.risk_violations,
                    "unauthorized_execution_findings": list(result.unauthorized_execution_findings),
                    "drift_events": result.drift_events,
                    "triggered_reviews": result.triggered_reviews,
                    "triggered_halts": result.triggered_halts,
                    "manual_events": result.manual_events,
                    "matured_decisions": result.matured_decisions,
                    "oos_years": window_sessions / 248,
                    "seed": seed,
                    "data_kind": str(data_kind),
                    "champion_run_id": result.champion_run_id,
                    "challenger_run_id": result.challenger_run_id,
                    "champion_stress_run_id": result.champion_stress_run_id,
                    "challenger_stress_run_id": result.challenger_stress_run_id,
                    "resumed": resuming,
                },
            )
        registered.append(RegisteredTrial(trial_id, hypothesis))
    return GenerationReport(
        generation_id, paper_run_id, tuple(finding_ids), tuple(registered), tuple(skipped)
    )


def evaluate_generation(
    services: Services,
    generation_id: str,
    gates: Gates,
    *,
    champion: StrategyConfig,
    policy: RiskPolicy,
    actor: str,
) -> list[dict[str, Any]]:
    """Holm's correction needs the whole family at once: every trial registered in this generation
    counts toward the denominator, whatever became of it.

    `champion` and `policy` are the live values the generation was run against -- the same ones
    the caller passed to `run_generation`. Each trial's `reproduced`/`leakage_findings` (EL-030)
    come from `trader.orchestration.integrity`, re-derived from these plus the trial's own
    registered inputs, never assumed true by construction.

    M5 Section 1 remediation: the family is *sealed* here, atomically, before anything else -- no
    further trial may register against this `generation_id` after this call starts (`register`
    checks `is_sealed`), so a second worker cannot grow the Holm denominator out from under a
    judgement already in progress. The verdict itself now enforces the actual Holm step-down
    result over the whole sealed family (`trader.validation.protocol.holm_rejections`), computed
    once, rather than giving each trial its own independently-adjusted confidence level: a trial
    whose own nominal evaluation (at the gate's un-adjusted `one_sided_confidence`) would otherwise
    read `PASSED` is downgraded to `INCONCLUSIVE` with `multiplicity_correction` specifically when
    Holm's cascading step-down does not reject it -- which, by construction, also blocks every
    later-ranked (higher-p-value) trial once an earlier one fails its own step, the real step-down
    property a per-trial independent threshold cannot reproduce."""
    with services.engine.begin() as c:
        experiments.seal(c, generation_id)
    with services.engine.connect() as c:
        rows = {
            r["trial_id"]: dict(r)
            for r in c.execute(
                select(t.experiment_events)
                .where(t.experiment_events.c.generation_id == generation_id)
                .where(t.experiment_events.c.event == "registered")
            ).mappings()
        }
        running = {
            r["trial_id"]: json.loads(r["metrics_json"])
            for r in c.execute(
                select(t.experiment_events)
                .where(t.experiment_events.c.generation_id == generation_id)
                .where(t.experiment_events.c.event == "running")
            ).mappings()
        }
        already = experiments.recorded_verdicts(c, generation_id)
    family_size = max(experiments.MAX_TRIALS_PER_GENERATION, len(rows))
    nominal_confidence = gates.improvement.one_sided_confidence

    _REVERSE_VERDICT_MAP = {v: k for k, v in _VERDICT_MAP.items()}
    datasets: dict[str, Any] = {}
    # M5 Section 3: one isolated database per dataset snapshot this generation touches, built once
    # and reused across every trial's reproducibility check -- never one per trial, since the
    # champion arm is identical for every trial in a generation and this database's own
    # content-addressing lets it reuse that one isolated computation, the same way the original
    # database does. Torn down only once, after every trial in the generation has been judged.
    isolated_services: dict[str, Services] = {}
    checks: dict[str, integrity.ReproducibilityCheck] = {}
    results: list[dict[str, object]] = []
    try:
        # M5 Section 1 hardening, finding 2: Holm's family-wide step-down is computed from
        # `p_values` below, and every entry in it must already be trustworthy *before* that
        # computation runs -- a single fabricated or simply unverified low p-value, if it were
        # allowed to influence the ranking, could make some *other*, legitimate challenger look
        # significant by occupying an earlier rank than it has actually earned. So every
        # not-yet-judged trial is verified here, first, against its own isolated rerun -- never
        # against `running[trial_id]`'s raw stored metrics, which is exactly the record a
        # reproducibility check exists to distrust. A trial whose rerun reproduces gets its
        # p-value from that rerun's own verified return series, using the registered seed (fixed
        # at registration, before any result existed -- never the seed recorded inside the same
        # stored metrics blob being verified). A trial that is invalid, missing a required
        # manifest field, or whose rerun does not reproduce gets the single most conservative
        # p-value there is, 1.0: it still counts toward `family_size` below (Holm's correction is
        # no weaker for everyone else because of it), but a p-value of 1.0 can never itself be
        # declared significant, and -- since ties break by `trial_id` and 1.0 always sorts last --
        # it can never displace a genuine trial into an earlier, tighter rank either. An
        # already-judged trial (a retry, or a later call judging the rest of this same sealed
        # family) is never re-verified: its own verified p-value was already computed, under this
        # same rule, at the moment its terminal verdict was recorded, and is simply read back from
        # that immutable, append-only event -- not recomputed from `running[trial_id]` again,
        # which would reopen exactly the same unverified-input problem this fix closes. The rare
        # legacy verdict recorded before this field existed falls back to 1.0 for the same
        # conservative reason as a failed verification, never to an unverified recomputation.
        p_values: dict[str, float] = {}
        # EL-031 corrective pass, finding 2: leakage/feature-provenance evidence, cached per run id
        # (finding 3's dedup -- the champion arm's run id repeats across every trial in a
        # generation, so this also avoids re-scanning identical content more than once) and reused
        # verbatim in the gate-evaluation loop below, never recomputed there. Final EL-031 pass:
        # holds the combined findings of `scan_leakage` + `scan_label_maturity` +
        # `scan_feature_provenance` for one run id -- all three now scan every one of a trial's
        # four run ids (champion/challenger, base/stress), not only `challenger_run_id`'s base arm.
        integrity_scan_cache: dict[str, list[str]] = {}
        leakage_reasons_by_trial: dict[str, list[str]] = {}
        for trial_id, verdict_row in already.items():
            if trial_id not in running:
                continue
            stored = json.loads(verdict_row["metrics_json"] or "{}")
            p_values[trial_id] = stored.get("raw_p_value", 1.0)
        for trial_id, metrics in running.items():
            if trial_id in already:
                continue
            registered_row = rows[trial_id]
            dataset_snapshot_id = registered_row["dataset_snapshot_id"]
            if dataset_snapshot_id not in datasets:
                _, datasets[dataset_snapshot_id], _ = services.load(dataset_snapshot_id)
            if dataset_snapshot_id not in isolated_services:
                isolated_services[dataset_snapshot_id] = integrity.build_isolated_services(
                    services, dataset_snapshot_id
                )
            check = integrity.verify_reproducibility(
                services,
                isolated_services[dataset_snapshot_id],
                datasets[dataset_snapshot_id],
                dataset_snapshot_id=dataset_snapshot_id,
                actor=actor,
                champion=champion,
                policy=policy,
                gates=gates,
                registered={
                    "hypothesis": json.loads(registered_row["hypothesis_json"]),
                    "champion_config_hash": registered_row["champion_config_hash"],
                    "challenger_config_hash": registered_row["challenger_config_hash"],
                    "policy_hash": registered_row["policy_hash"],
                    "source_revision": registered_row["source_revision"],
                    "window_start": registered_row["window_start"],
                    "window_end": registered_row["window_end"],
                    "window_fingerprint": registered_row["window_fingerprint"],
                    "seed": registered_row["seed"],
                    "gates_hash": registered_row["gates_hash"],
                },
                stored_metrics=metrics,
            )
            checks[trial_id] = check
            # EL-031 corrective pass, finding 2: leakage/feature-provenance evidence must be known
            # *before* this trial's p-value is decided -- not only after, when gates are evaluated.
            # A trial that reproduces cleanly but is leaky must contribute the same conservative
            # p=1.0 a failed reproduction does, so a leak can never buy an earlier (tighter) Holm
            # rank for some other, honest trial by occupying a more significant slot than its own
            # (illegitimate) evidence actually earns it. It still counts toward `family_size`.
            run_ids: set[str] = {
                rid for rid in (
                    check.champion_run_id, check.challenger_run_id,
                    check.champion_stress_run_id, check.challenger_stress_run_id,
                ) if rid is not None
            }  # fmt: skip
            leakage_reasons: list[str] = []
            if run_ids:
                with services.engine.connect() as c:
                    for scanned_run_id in run_ids:
                        if scanned_run_id not in integrity_scan_cache:
                            integrity_scan_cache[scanned_run_id] = (
                                integrity.scan_leakage(c, datasets[dataset_snapshot_id], scanned_run_id)
                                + integrity.scan_label_maturity(
                                    c, datasets[dataset_snapshot_id], scanned_run_id
                                )
                                + integrity.scan_feature_provenance(
                                    c, datasets[dataset_snapshot_id], scanned_run_id, champion.eligibility
                                )
                            )
                        leakage_reasons += integrity_scan_cache[scanned_run_id]
            leakage_reasons_by_trial[trial_id] = leakage_reasons
            if check.reproduced and check.isolated is not None and not leakage_reasons:
                p_values[trial_id] = trial_p_value(
                    check.isolated.challenger_base, check.isolated.champion_base, seed=registered_row["seed"]
                )
            else:
                p_values[trial_id] = 1.0

        holm_significant = holm_rejections(p_values, family_size=family_size, alpha=HOLM_ALPHA)

        for rank, (trial_id, raw_p_value) in enumerate(
            sorted(p_values.items(), key=lambda item: (item[1], item[0]))
        ):
            adjusted_alpha = HOLM_ALPHA / (family_size - rank)
            if trial_id in already:
                # M5-06: a trial already judged by an earlier call over this same generation (a
                # retry, a duplicate request, a second worker) is reported as-is, never re-judged:
                # re-running this body would re-execute `record_verdict`, which appends a second
                # verdict event *and* a second holdout-window row for the same trial every call.
                verdict_row = already[trial_id]
                stored = json.loads(verdict_row["metrics_json"] or "{}")
                results.append(
                    {
                        "trial_id": trial_id,
                        "verdict": _REVERSE_VERDICT_MAP[verdict_row["event"]],
                        "failed_gates": json.loads(verdict_row["failed_gates_json"]),
                        "confidence": nominal_confidence,
                        "raw_p_value": stored.get("raw_p_value", raw_p_value),
                        "adjusted_alpha": stored.get("adjusted_alpha", adjusted_alpha),
                        "rank": stored.get("rank", rank),
                        "family_size": stored.get("family_size", family_size),
                        "holm_rejected": stored.get("holm_rejected", trial_id in holm_significant),
                        "integrity_reasons": stored.get("integrity_reasons", []),
                    }
                )
                continue
            # `check` was already computed, against the isolated rerun, in the verification pass
            # above -- before Holm's step-down ran -- and is reused here rather than re-verified,
            # both to avoid running the same independent rerun twice and to keep this trial's gate
            # evaluation bound to the exact same verification result its p-value came from.
            registered_row, metrics, check = rows[trial_id], running[trial_id], checks[trial_id]
            # EL-031 corrective pass, finding 2: reused verbatim from the verification pass above
            # (where it was already computed, before Holm's ranking ran) -- never recomputed here.
            leakage_reasons = leakage_reasons_by_trial[trial_id]
            # M5 Section 1 hardening, finding 2: every gate input comes from the isolated replay
            # (`check.isolated`) when one ran -- computed from scratch, from this trial's
            # registered inputs, in a database that has never seen any of this trial's own rows --
            # never from `stored_metrics`. The only time there is no isolated replay to use is when
            # `verify_reproducibility` failed closed *before* running one (a malformed hypothesis, a
            # hash mismatch); `reproduced` is already `False` in that case, so the integrity gate
            # rejects the trial regardless of which numbers feed the rest of `compute()` -- falling
            # back to the stored record there only keeps `compute()` from raising on mismatched or
            # empty return series, never changes the verdict.
            isolated = check.isolated
            computed = compute(
                data_kind=DataKind(metrics["data_kind"]),
                champion_base=isolated.champion_base if isolated else _arm(metrics["champion_base"]),
                challenger_base=isolated.challenger_base if isolated else _arm(metrics["challenger_base"]),
                champion_stress=isolated.champion_stress if isolated else _arm(metrics["champion_stress"]),
                challenger_stress=(
                    isolated.challenger_stress if isolated else _arm(metrics["challenger_stress"])
                ),
                oos_years=check.window_sessions / 248 if check.window_sessions else metrics["oos_years"],
                matured_decisions=isolated.matured_decisions if isolated else metrics["matured_decisions"],
                leakage_findings=len(leakage_reasons),
                risk_violations=isolated.risk_violations if isolated else metrics["risk_violations"],
                reproduced=check.reproduced,
                confidence=nominal_confidence,
                seed=registered_row["seed"],
            )
            verdict, failed = evaluate(computed, gates)
            holm_rejected = trial_id in holm_significant
            if verdict == "PASSED" and not holm_rejected:
                # The whole point of the correction: a trial that would otherwise read PASSED at
                # the gate's own nominal confidence is blocked specifically because Holm's
                # step-down, applied once over the sealed family, did not declare it significant --
                # not because of any other gate, and not silently folded into
                # "min_point_estimate_pct" or "materiality_margin_pct" (which this trial, by
                # construction, already cleared).
                verdict, failed = "INCONCLUSIVE", ["multiplicity_correction"]
            integrity_reasons = list(check.reasons) + leakage_reasons
            outcome = _VERDICT_MAP[verdict]
            metrics_row = _metrics_json(computed)
            metrics_row["integrity_reasons"] = integrity_reasons
            metrics_row["raw_p_value"] = raw_p_value
            metrics_row["adjusted_alpha"] = adjusted_alpha
            metrics_row["rank"] = rank
            metrics_row["family_size"] = family_size
            metrics_row["holm_rejected"] = holm_rejected
            try:
                # `record_verdict` re-checks `window_reused` itself, atomically with the
                # verdict/holdout insert below (M5 Section 1 hardening, finding 3) -- never checked
                # here first, in a separate transaction, which would leave a gap between the check
                # and the insert for a concurrently-evaluating, overlapping-window generation to
                # slip through. `outcome`/`failed` are overwritten with whatever it actually
                # persisted (which may differ from what was computed above, if that atomic re-check
                # found the window already claimed), so this call's own report matches the database.
                with services.engine.begin() as c:
                    outcome, failed = experiments.record_verdict(
                        c, trial_id, generation_id, outcome, failed_gates=failed, metrics=metrics_row
                    )
                verdict = cast(Verdict, _REVERSE_VERDICT_MAP[outcome])
            except Conflict:
                # M5 Section 1 hardening, finding 3 ("atomic evaluation"): a second, concurrent
                # `evaluate_generation` call over this same (now-sealed) generation reached this
                # same trial first and already recorded its terminal verdict -- caught here by the
                # database's own `uq_experiment_terminal_verdict` index, not by the `already` lookup
                # at the top of this loop (which only sees verdicts committed *before* this call
                # started). The two evaluators computed the identical verdict from the identical
                # sealed family and registered inputs -- Holm's step-down is deterministic over a
                # fixed family -- so this call returns the other evaluator's persisted result
                # instead of raising, the same "one persisted result" guarantee the `already`
                # branch above already gives a trial judged by an *earlier* call.
                with services.engine.connect() as c:
                    verdict_row = experiments.recorded_verdicts(c, generation_id)[trial_id]
                stored = json.loads(verdict_row["metrics_json"] or "{}")
                results.append(
                    {
                        "trial_id": trial_id,
                        "verdict": _REVERSE_VERDICT_MAP[verdict_row["event"]],
                        "failed_gates": json.loads(verdict_row["failed_gates_json"]),
                        "confidence": nominal_confidence,
                        "raw_p_value": stored.get("raw_p_value", raw_p_value),
                        "adjusted_alpha": stored.get("adjusted_alpha", adjusted_alpha),
                        "rank": stored.get("rank", rank),
                        "family_size": stored.get("family_size", family_size),
                        "holm_rejected": stored.get("holm_rejected", holm_rejected),
                        "integrity_reasons": stored.get("integrity_reasons", integrity_reasons),
                    }
                )
                continue
            results.append(
                {
                    "trial_id": trial_id,
                    "verdict": verdict,
                    "failed_gates": failed,
                    "confidence": nominal_confidence,
                    "raw_p_value": raw_p_value,
                    "adjusted_alpha": adjusted_alpha,
                    "rank": rank,
                    "family_size": family_size,
                    "holm_rejected": holm_rejected,
                    "integrity_reasons": integrity_reasons,
                }
            )
    finally:
        for isolated_service in isolated_services.values():
            shutil.rmtree(isolated_service.data_dir, ignore_errors=True)
    return results


_JSON_FIELDS = ("hypothesis", "finding_ids", "metrics", "failed_gates")


def list_experiments(services: Services, generation_id: str | None = None) -> list[dict[str, Any]]:
    """A pure read: decodes `experiments.list_trials`'s stored JSON text into real objects for
    display. Never fits a model, never runs a backtest, never writes a row."""
    with services.engine.connect() as c:
        trials = experiments.list_trials(c, generation_id)
    for row in trials:
        for key in _JSON_FIELDS:
            if row[key] is not None:
                row[key] = json.loads(row[key])
    return trials


def list_generations(services: Services) -> list[str]:
    with services.engine.connect() as c:
        rows = c.execute(
            select(t.experiment_events.c.generation_id)
            .where(t.experiment_events.c.event == "registered")
            .distinct()
            .order_by(t.experiment_events.c.generation_id)
        )
        return [r for (r,) in rows]


def list_findings(services: Services, paper_run_id: str | None = None) -> list[dict[str, Any]]:
    query = select(t.critic_findings).order_by(t.critic_findings.c.created_at.desc())
    if paper_run_id is not None:
        query = query.where(t.critic_findings.c.paper_run_id == paper_run_id)
    with services.engine.connect() as c:
        rows = [dict(r) for r in c.execute(query).mappings()]
    for row in rows:
        row["decision_ids"] = json.loads(row.pop("decision_ids_json"))
    return rows
