"""M5 Section 2: the shadow engine (synthetic-data research only).

A shadow run replays a `PASSED` trial's champion and challenger forward over synthetic sessions
strictly after the trial's own evaluation window -- sessions its backtest never scored, on the
same dataset snapshot. It is historical replay over already-known synthetic data, never forward
evidence: every read model this module returns carries `SIMULATED_SHADOW_LABEL`, and nothing here
promotes, activates, rolls back, or sets `approved_by`. See docs/M5_SECTION_2_PLAN.md for the
approved design this module implements.

Eligibility (`check_eligibility`/`start`), re-verified at the moment of the request rather than
trusted from a stored verdict row: a trial must have a terminal `PASSED` verdict, must be
registered under the gates currently in force, must have no other open shadow run for the same
challenger, and -- the core of "fresh, post-fix validated" -- `trader.orchestration.integrity.
verify_reproducibility` must be re-run right now and still report `reproduced=True`. This is EL-040's
"verify before trusting a stored number" principle extended to the shadow boundary: a `PASSED`
verdict recorded before this session's fixes is not automatically eligible, but becomes eligible
the moment it is re-verified under the fixed pipeline -- no separate manual re-grading step.

Isolation: each shadow run gets two dedicated, persistent databases -- one per arm
(`services.data_dir/shadow/<shadow_run_id>/champion/` and `.../challenger/`) -- never the live
`services` database and never one database shared between the two arms. `trader.paper.store.
risk_state` is account-wide within whatever database it is read from -- the latest risk event in a
database wins, regardless of which run_id wrote it ("a new run cannot escape a halt"). That is
exactly why a champion and challenger sharing *one* database (as `trader.orchestration.backtest.
run_window` deliberately does, for a single trial's own paired comparison) would let one arm's
risk halt leak into the other's risk state here: a planted halt in the challenger must never affect
the champion's own risk ratchet, or vice versa, within one shadow run. Giving each arm its own
database file is what actually guarantees that. `shadow_events` and `shadow_steps` -- the audit
trail and the per-session NAV/risk comparison -- are cross-arm by nature and live in the *outer*
`services` database instead, never in either arm's own database (EL-044/EL-045; see `advance`).
The two arms are still advanced in lockstep: one `advance()` call drives both to the same target
session, each from its own current position in its own database.

`trader.shadow` imports `paper`, `orchestration` (for `PaperService`/`integrity`) and `experiments`/
`researcher` (to read a trial's registered inputs and rebuild its challenger) -- never `registry`
(the registry's `approved_by` field) and never `risk` directly (the real risk gate is only ever
reached indirectly, through `PaperService`/`Engine`, the same way every other caller reaches it).
`tests/security/test_boundaries.py` enforces this.
"""

from __future__ import annotations

import fcntl
import json
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from trader import experiments, researcher
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.domain import DataKind, Dataset
from trader.errors import Conflict, NotFound
from trader.experiments import MAX_TRIALS_PER_GENERATION
from trader.orchestration import integrity
from trader.orchestration.learning_loop import HOLM_ALPHA
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services, code_hash
from trader.paper import store
from trader.risk.policy import RiskPolicy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import Gates, gates_hash
from trader.validation.gates import evaluate as evaluate_gates
from trader.validation.metrics import compute as compute_metrics
from trader.validation.metrics import trial_p_value

SIMULATED_SHADOW_LABEL = (
    "SIMULATED SHADOW — historical replay of already-known synthetic data, not forward evidence"
)

_IGNORED_COLUMNS = ("seq", "at", "run_id", "risk_seq")
_COMPARED_TABLES = (
    t.decisions,
    t.decision_outcomes,
    t.paper_orders,
    t.order_events,
    t.paper_valuations,
    t.risk_events,
    t.paper_ledger,
)


class ShadowIneligible(Conflict):
    """A trial failed one of the eligibility checks (docs/M5_SECTION_2_PLAN.md §3); the specific
    reason is this exception's own message."""


class ShadowClosed(Conflict):
    pass


def _now() -> str:
    return datetime.now(UTC).isoformat()


def compute_shadow_run_id(
    trial_id: str,
    champion_config_hash: str,
    challenger_config_hash: str,
    policy_hash: str,
    gates_hash_value: str,
    dataset_snapshot_id: str,
    window_start_session: str,
) -> str:
    """Content-addressed: two independent `start()` calls for the same trial under the same
    (champion, challenger, policy, gates, dataset, window-start) inputs collide on one id rather
    than creating two shadow runs, and any later re-derivation can confirm nothing was edited."""
    return sha256(
        canonical(
            [
                trial_id,
                champion_config_hash,
                challenger_config_hash,
                policy_hash,
                gates_hash_value,
                dataset_snapshot_id,
                window_start_session,
            ]
        ).encode()
    )


def _registered(connection: Any, trial_id: str) -> dict[str, Any]:
    row = (
        connection.execute(
            select(t.experiment_events)
            .where(t.experiment_events.c.trial_id == trial_id)
            .where(t.experiment_events.c.event == "registered")
        )
        .mappings()
        .first()
    )
    if row is None:
        raise NotFound(f"no trial {trial_id} is registered")
    return dict(row)


def _verdict(connection: Any, trial_id: str) -> dict[str, Any] | None:
    row = (
        connection.execute(
            select(t.experiment_events)
            .where(t.experiment_events.c.trial_id == trial_id)
            .where(t.experiment_events.c.event.in_(("passed", "rejected", "inconclusive")))
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _stored_metrics(connection: Any, trial_id: str) -> dict[str, Any]:
    row = connection.execute(
        select(t.experiment_events.c.metrics_json)
        .where(t.experiment_events.c.trial_id == trial_id)
        .where(t.experiment_events.c.event == "running")
    ).scalar()
    return json.loads(row) if row else {}


def _created(connection: Any, shadow_run_id: str) -> dict[str, Any] | None:
    row = (
        connection.execute(
            select(t.shadow_events)
            .where(t.shadow_events.c.shadow_run_id == shadow_run_id)
            .where(t.shadow_events.c.event == "created")
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _closed(connection: Any, shadow_run_id: str) -> dict[str, Any] | None:
    row = (
        connection.execute(
            select(t.shadow_events)
            .where(t.shadow_events.c.shadow_run_id == shadow_run_id)
            .where(t.shadow_events.c.event == "closed")
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _open_shadow_run(connection: Any, challenger_config_hash: str) -> str | None:
    """None if no shadow run for this exact challenger is open; otherwise the open run's own id --
    one challenger, one active shadow run at a time (docs/M5_SECTION_2_PLAN.md §3.4)."""
    run_ids = connection.execute(
        select(t.shadow_events.c.shadow_run_id)
        .where(t.shadow_events.c.event == "created")
        .where(t.shadow_events.c.challenger_config_hash == challenger_config_hash)
    ).scalars()
    for run_id in run_ids:
        if _closed(connection, run_id) is None:
            return str(run_id)
    return None


def _rebuild_challenger(registered: dict[str, Any], champion: StrategyConfig) -> StrategyConfig:
    hypothesis_row = json.loads(registered["hypothesis_json"])
    hypothesis = researcher.Hypothesis(**{**hypothesis_row, "evidence": tuple(hypothesis_row["evidence"])})
    return hypothesis.candidate(champion)


def _window_start_index(data: Dataset, window_start_session: str) -> int:
    return data.sessions.index(date.fromisoformat(window_start_session))


def _arm_data_dir(services: Services, shadow_run_id: str, arm: str) -> Path:
    return services.data_dir / "shadow" / shadow_run_id / arm


def _copy_snapshot_rows(source_engine: Any, dest_engine: Any, dataset_snapshot_id: str) -> None:
    """Copies across only the three small provenance rows `Services.load` needs to resolve this
    dataset id -- the same subset `trader.orchestration.integrity.build_isolated_services` copies,
    and for the same reason: the dataset's own immutable, content-addressed bytes are the fixed
    thing a reproduction is checked *against*, not the computed output under test."""
    with source_engine.connect() as source, dest_engine.begin() as dest:
        if dest.execute(select(t.snapshots.c.id).where(t.snapshots.c.id == dataset_snapshot_id)).first():
            return
        snapshot_row = dict(
            source.execute(
                select(t.snapshots).where(t.snapshots.c.id == dataset_snapshot_id)
            ).mappings().one()
        )
        provider_id, rights_policy_id = snapshot_row["provider_id"], snapshot_row["rights_policy_id"]
        if not dest.execute(select(t.providers.c.id).where(t.providers.c.id == provider_id)).first():
            provider_row = source.execute(
                select(t.providers).where(t.providers.c.id == provider_id)
            ).mappings().one()
            dest.execute(insert(t.providers).values(**dict(provider_row)))
        rights_exists = dest.execute(
            select(t.rights_policies.c.id).where(t.rights_policies.c.id == rights_policy_id)
        ).first()
        if not rights_exists:
            dest.execute(
                insert(t.rights_policies).values(
                    **dict(
                        source.execute(
                            select(t.rights_policies).where(t.rights_policies.c.id == rights_policy_id)
                        )
                        .mappings()
                        .one()
                    )
                )
            )
        dest.execute(insert(t.snapshots).values(**snapshot_row))


def _open_arm_services(
    services: Services, shadow_run_id: str, dataset_snapshot_id: str, arm: str
) -> Services:
    """A dedicated, persistent database for this one shadow run's own champion -- or challenger --
    paper run, never shared with the other arm. See this module's own docstring for why that
    separation (not merely a distinct `run_id`) is what actually isolates each arm's own risk
    ratchet. Idempotent: calling this again for the same `(shadow_run_id, arm)` reopens the same
    database rather than recreating it."""
    arm_dir = _arm_data_dir(services, shadow_run_id, arm)
    snapshots_link = arm_dir / "snapshots"
    if not snapshots_link.exists():
        arm_dir.mkdir(parents=True, exist_ok=True)
        snapshots_link.symlink_to((services.data_dir / "snapshots").resolve())
    arm_services = Services(arm_dir)
    _copy_snapshot_rows(services.engine, arm_services.engine, dataset_snapshot_id)
    return arm_services


def _open_arm_pair(
    services: Services, shadow_run_id: str, dataset_snapshot_id: str
) -> tuple[Services, Services]:
    return (
        _open_arm_services(services, shadow_run_id, dataset_snapshot_id, "champion"),
        _open_arm_services(services, shadow_run_id, dataset_snapshot_id, "challenger"),
    )


@contextmanager
def _shadow_run_lock(services: Services, shadow_run_id: str) -> Iterator[None]:
    """M5-02 corrective pass, outstanding item 1 (cross-process serialization): `advance()`'s own
    read-current-position-then-advance sequence (reading each arm's own `paper_steps`, computing
    `remaining`, then calling `PaperService.advance`) is not itself atomic against a *second*
    process doing the same thing for the same `shadow_run_id` -- two processes could both read the
    same "current position" before either has advanced, then both call `PaperService.advance` with
    the same `remaining`, overshooting the shared, already-persisted `target_index` by double.
    `close()` racing a still-running `advance()` has the same shape: without a shared lock, `close()`
    could record `closed` while an `advance()` call that read `created`/`closed` a moment earlier is
    still mid-flight, letting that advance keep running (and writing `shadow_steps`) after the run
    is supposed to be closed.

    An OS file lock (`fcntl.flock`, exclusive, blocking) on one file per `shadow_run_id` serializes
    every `start`/`advance`/`close` call for that run, across threads *and* processes on this
    machine (the lock is held by the open file description, not the process, so two different
    `open()` calls -- whether from two threads or two `edgeloop` processes -- block each other the
    same way): whichever call acquires the lock first runs its entire critical section (including
    its own closed-check) to completion before the next one even reads `created`/`closed`, so a
    same-ID retry, a different-ID concurrent request, and a `close()` racing an `advance()` are all
    serialized onto one total order rather than interleaving."""
    lock_dir = services.data_dir / "shadow_locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / f"{shadow_run_id}.lock"
    with open(lock_path, "w") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@dataclass(frozen=True)
class EligibilityCheck:
    eligible: bool
    reason: str | None
    check: integrity.ReproducibilityCheck | None


def check_eligibility(
    services: Services,
    isolated: Services,
    trial_id: str,
    *,
    champion: StrategyConfig,
    policy: RiskPolicy,
    gates: Gates,
    actor: str,
) -> EligibilityCheck:
    """docs/M5_SECTION_2_PLAN.md §3, checks 1-4, re-verified now rather than trusted from a stored
    row. `isolated` is a database built by `trader.orchestration.integrity.build_isolated_services`
    for check 3's reproducibility re-run -- the caller owns its lifecycle, the same contract
    `integrity.verify_reproducibility` itself documents.

    M5-02 corrective pass, outstanding item 2: the first corrective pass's own re-derived p-value
    check, against the fixed single-trial Holm floor (`alpha / MAX_TRIALS_PER_GENERATION`), is
    *not* proof that this trial's `PASSED` verdict came from a genuine sealed-family evaluation --
    it only proves this trial would individually clear the most conservative possible floor. A
    generation with *more* than `MAX_TRIALS_PER_GENERATION` trials has a smaller, stricter real
    Holm floor (`alpha / family_size`) than that fixed floor, so a trial from a larger real family
    that would not actually have been Holm-significant could still pass the fixed-floor check. Below,
    before any statistics are re-derived, eligibility is bound to the genuine provenance that only
    a real `evaluate_generation` call produces: (a) the trial's own generation must be *sealed*
    (`experiments.is_sealed`) -- `evaluate_generation` seals a generation atomically before judging
    it, and nothing else in this codebase calls `seal`, so an unsealed generation's "passed" event
    cannot have come from that real pipeline; (b) this trial must *own* a `holdout_windows` row --
    `record_verdict` is the only place that inserts one, atomically with the verdict itself, so a
    verdict event inserted directly (bypassing `record_verdict`) has no such row even if some other,
    unrelated generation happens to be sealed; (c) the evaluation must be bound to synthetic data
    under the synthetic risk policy this shadow engine is scoped to, not merely "whatever policy
    object the caller happened to pass"; and (d) the single-trial statistical re-check below uses
    this trial's own *actual* sealed family size (the real count of trials registered against its
    generation, which cannot grow after sealing), re-derived independently rather than read from
    the stored metrics, so a family larger than the fixed floor's assumed 20 is judged against the
    correspondingly stricter real Holm threshold, never the more lenient fixed one."""
    with services.engine.connect() as c:
        registered = _registered(c, trial_id)
        verdict = _verdict(c, trial_id)
        stored_metrics = _stored_metrics(c, trial_id)
        open_run = _open_shadow_run(c, registered["challenger_config_hash"])
    if verdict is None or verdict["event"] != "passed":
        return EligibilityCheck(False, f"trial {trial_id} has no PASSED verdict", None)
    gates_hash_value = gates_hash(gates)
    if registered["gates_hash"] != gates_hash_value:
        return EligibilityCheck(
            False,
            "trial was registered under a different evaluation-gates configuration than the one "
            "shadow eligibility is being checked against",
            None,
        )
    if open_run is not None:
        return EligibilityCheck(False, f"challenger already has an open shadow run ({open_run})", None)
    generation_id = verdict["generation_id"]
    with services.engine.connect() as c:
        generation_sealed = experiments.is_sealed(c, generation_id)
        actual_family_size = max(MAX_TRIALS_PER_GENERATION, experiments.trial_count(c, generation_id))
        holdout_row = c.execute(
            select(t.holdout_windows.c.seq).where(t.holdout_windows.c.trial_id == trial_id)
        ).first()
    if not generation_sealed:
        return EligibilityCheck(
            False,
            f"generation {generation_id} is not sealed: a genuine evaluate_generation call seals "
            "its generation atomically before judging any trial in it, so an unsealed generation's "
            "verdict cannot have come from the real sealed-family Holm step-down -- the stored "
            "verdict cannot be trusted as genuine",
            None,
        )
    if registered["lineage_key"] and holdout_row is None:
        return EligibilityCheck(
            False,
            f"trial {trial_id} owns no holdout_windows row: only experiments.record_verdict inserts "
            "one, atomically with the verdict itself, so a verdict event recorded by any other path "
            "has no genuine holdout claim behind it -- the stored verdict cannot be trusted as genuine",
            None,
        )
    if stored_metrics.get("data_kind") != str(DataKind.SYNTHETIC):
        return EligibilityCheck(
            False,
            f"trial {trial_id} was evaluated against data_kind "
            f"{stored_metrics.get('data_kind')!r}, not {DataKind.SYNTHETIC!s} -- this shadow engine "
            "is scoped to synthetic-data research only",
            None,
        )
    if not policy.synthetic_only or policy.id != "synthetic-test-v2":
        return EligibilityCheck(
            False,
            f"the risk policy this eligibility check is being run under (id={policy.id!r}, "
            f"synthetic_only={policy.synthetic_only}) is not the synthetic-test-v2 policy this "
            "shadow engine is scoped to",
            None,
        )
    dataset_snapshot_id = registered["dataset_snapshot_id"]
    _, data, _ = services.load(dataset_snapshot_id)
    check = integrity.verify_reproducibility(
        services,
        isolated,
        data,
        dataset_snapshot_id=dataset_snapshot_id,
        actor=actor,
        champion=champion,
        policy=policy,
        gates=gates,
        registered={
            "hypothesis": json.loads(registered["hypothesis_json"]),
            "champion_config_hash": registered["champion_config_hash"],
            "challenger_config_hash": registered["challenger_config_hash"],
            "policy_hash": registered["policy_hash"],
            "source_revision": registered["source_revision"],
            "window_start": registered["window_start"],
            "window_end": registered["window_end"],
            "window_fingerprint": registered["window_fingerprint"],
            "seed": registered["seed"],
            "gates_hash": registered["gates_hash"],
        },
        stored_metrics=stored_metrics,
    )
    if not check.reproduced:
        return EligibilityCheck(False, f"reproducibility re-check failed: {'; '.join(check.reasons)}", check)
    # M5-02 corrective pass: a stored `passed` event is never trusted at face value -- a manually
    # inserted verdict, a legacy verdict from before a fix, or a verdict whose evaluation evidence
    # was tampered with would all otherwise sail through checks 1-4 above (which only verify that
    # the *backtest* reproduces, not that it was ever actually judged PASSED by the real gates).
    # Here the verdict itself is independently re-derived, from scratch, against the isolated
    # rerun's own verified metrics (`check.isolated`) -- never against the stored metrics blob --
    # mirroring exactly what `learning_loop.evaluate_generation` does for a not-yet-judged trial.
    # The single-trial Holm floor (`alpha / MAX_TRIALS_PER_GENERATION`) is applied directly rather
    # than re-deriving this trial's exact rank within its own (possibly larger) sealed family: that
    # family-wide rank can only ever make the bar *stricter*, so re-checking against the worst-case
    # single-trial floor is the conservative, fail-closed substitute for re-running the whole
    # family's Holm step-down here.
    assert check.isolated is not None and check.challenger_run_id is not None  # guaranteed by `reproduced`
    # EL-031, 2026-12-28, corrective pass finding 3 (expanded in the final corrective pass):
    # `scan_leakage`/`scan_label_maturity`/`scan_feature_provenance` are all three scanned for
    # every arm this trial actually produced (champion and challenger, base and stressed), not
    # only the challenger's base arm, deduplicating identical content-addressed run ids rather
    # than scanning the same run twice.
    run_ids: set[str] = {
        rid for rid in (
            check.champion_run_id, check.challenger_run_id,
            check.champion_stress_run_id, check.challenger_stress_run_id,
        ) if rid is not None
    }  # fmt: skip
    leakage_reasons: list[str] = []
    with services.engine.connect() as c:
        for scanned_run_id in run_ids:
            leakage_reasons += integrity.scan_leakage(c, data, scanned_run_id)
            leakage_reasons += integrity.scan_label_maturity(c, data, scanned_run_id)
            leakage_reasons += integrity.scan_feature_provenance(
                c, data, scanned_run_id, champion.eligibility
            )
    recomputed = compute_metrics(
        data_kind=DataKind(stored_metrics["data_kind"]),
        champion_base=check.isolated.champion_base,
        challenger_base=check.isolated.challenger_base,
        champion_stress=check.isolated.champion_stress,
        challenger_stress=check.isolated.challenger_stress,
        oos_years=(check.window_sessions / 248) if check.window_sessions else stored_metrics["oos_years"],
        matured_decisions=check.isolated.matured_decisions,
        leakage_findings=len(leakage_reasons),
        risk_violations=check.isolated.risk_violations,
        reproduced=True,
        confidence=gates.improvement.one_sided_confidence,
        seed=registered["seed"],
    )
    nominal_verdict, nominal_failed = evaluate_gates(recomputed, gates)
    if nominal_verdict != "PASSED":
        return EligibilityCheck(
            False,
            "independent re-evaluation of this trial's own reproduced metrics does not confirm a "
            f"PASSED verdict (recomputed: {nominal_verdict}, failed gates: {nominal_failed}) -- the "
            "stored verdict cannot be trusted as genuine",
            check,
        )
    raw_p_value = trial_p_value(
        check.isolated.challenger_base, check.isolated.champion_base, seed=registered["seed"]
    )
    # M5-02 corrective pass, outstanding item 2: the single-trial floor uses this trial's own
    # *actual* sealed family size (`actual_family_size`, re-derived above from the real count of
    # trials registered against its now-sealed generation -- a count that cannot grow further),
    # never the fixed worst-case-20 floor the first corrective pass used. A family larger than 20
    # has a smaller, stricter real Holm floor than that fixed one; using the real family size here
    # means a trial from a larger family is judged against the threshold it would actually have
    # had to clear, not a more lenient stand-in.
    single_trial_alpha = HOLM_ALPHA / actual_family_size
    stored_family_size = stored_metrics.get("family_size")
    if stored_family_size is not None and stored_family_size != actual_family_size:
        return EligibilityCheck(
            False,
            f"family_size mismatch: the stored metrics record this trial's generation as having "
            f"{stored_family_size} trials, but {actual_family_size} are actually registered against "
            f"its (sealed) generation {generation_id} -- the stored verdict cannot be trusted as genuine",
            check,
        )
    if raw_p_value > single_trial_alpha:
        return EligibilityCheck(
            False,
            f"independent re-evaluation gives raw p-value {raw_p_value} against this trial's own "
            f"sealed-family single-trial Holm floor {single_trial_alpha} (family_size="
            f"{actual_family_size}): this trial's own PASSED verdict does not survive the "
            "anti-multiplicity-correction check -- the stored verdict cannot be trusted as genuine",
            check,
        )
    return EligibilityCheck(True, None, check)


def start(
    services: Services,
    isolated: Services,
    trial_id: str,
    *,
    champion: StrategyConfig,
    policy: RiskPolicy,
    gates: Gates,
    actor: str,
) -> str:
    """Refuses (does not insert) on any eligibility failure, raising `ShadowIneligible` with the
    specific reason -- the same fail-closed posture `integrity.verify_reproducibility` already
    uses. Pins `champion_run_id`/`challenger_run_id`/`window_start_session` at creation, from this
    trial's own registered inputs -- never re-derived later from a live, possibly-since-edited
    `StrategyConfig`."""
    check = check_eligibility(
        services, isolated, trial_id, champion=champion, policy=policy, gates=gates, actor=actor
    )
    if not check.eligible:
        raise ShadowIneligible(check.reason)
    with services.engine.connect() as c:
        registered = _registered(c, trial_id)
    challenger = _rebuild_challenger(registered, champion)
    dataset_snapshot_id = registered["dataset_snapshot_id"]
    _, data, _ = services.load(dataset_snapshot_id)
    window_end_index = data.sessions.index(date.fromisoformat(registered["window_end"]))
    if window_end_index + 1 >= len(data.sessions):
        raise ShadowIneligible(
            "no sessions remain after this trial's own evaluation window on this dataset "
            "snapshot -- nothing to shadow"
        )
    window_start_session = str(data.sessions[window_end_index + 1])
    gates_hash_value = gates_hash(gates)
    shadow_run_id = compute_shadow_run_id(
        trial_id,
        registered["champion_config_hash"],
        registered["challenger_config_hash"],
        policy.hash,
        gates_hash_value,
        dataset_snapshot_id,
        window_start_session,
    )
    # M5-02 corrective pass, outstanding item 1: everything from here on, for this specific
    # content-addressed `shadow_run_id`, runs under the same per-run lock `advance()`/`close()`
    # use -- a concurrent `start()` for the very same trial/inputs (which always computes the same
    # id) is therefore serialized against this one rather than racing it, and a `close()` racing a
    # not-yet-fully-created run is impossible for the same reason.
    with _shadow_run_lock(services, shadow_run_id):
        champion_services, challenger_services = _open_arm_pair(services, shadow_run_id, dataset_snapshot_id)
        champion_run_id = PaperService(champion_services).create_run(
            dataset_snapshot_id, actor, strategy=champion, policy=policy, start_index=window_end_index + 1
        )
        challenger_run_id = PaperService(challenger_services).create_run(
            dataset_snapshot_id, actor, strategy=challenger, policy=policy, start_index=window_end_index + 1
        )
        validation_manifest_hash = sha256(
            canonical(
                {
                    "trial_id": trial_id,
                    "champion_config_hash": registered["champion_config_hash"],
                    "challenger_config_hash": registered["challenger_config_hash"],
                    "window_start": registered["window_start"],
                    "window_end": registered["window_end"],
                    "seed": registered["seed"],
                    "gates_hash": registered["gates_hash"],
                    "isolated_rerun_challenger_run_id": (
                        check.check.challenger_run_id if check.check else None
                    ),
                    "isolated_rerun_window_sessions": check.check.window_sessions if check.check else None,
                }
            ).encode()
        )
        with store.write(services.engine) as c:
            if _open_shadow_run(c, registered["challenger_config_hash"]) is not None:
                raise ShadowIneligible(
                    "challenger already has an open shadow run (lost a race to start one)"
                )
            try:
                c.execute(
                    insert(t.shadow_events).values(
                        shadow_run_id=shadow_run_id,
                        trial_id=trial_id,
                        event="created",
                        champion_config_hash=registered["champion_config_hash"],
                        challenger_config_hash=registered["challenger_config_hash"],
                        champion_run_id=champion_run_id,
                        challenger_run_id=challenger_run_id,
                        policy_hash=policy.hash,
                        gates_hash=gates_hash_value,
                        dataset_snapshot_id=dataset_snapshot_id,
                        window_start_session=window_start_session,
                        code_hash=code_hash(),
                        validation_manifest_hash=validation_manifest_hash,
                        actor=actor,
                        at=_now(),
                    )
                )
            except IntegrityError:
                pass  # uq_shadow_created: an identical concurrent start() already created this id
        return shadow_run_id


def advance(
    services: Services,
    shadow_run_id: str,
    sessions: int,
    *,
    request_id: str,
    actor: str,
) -> dict[str, Any]:
    """EL-046 (point 4 of the M5-02 corrective pass): the previous implementation passed
    `target_index - start_index + 1` -- an *absolute* session count from the window's own start --
    as the `sessions` argument to `PaperService.advance`, which processes `sessions` *additional*
    sessions from wherever that run already is. A retry, or a second call reusing the same relative
    count, re-advanced each arm by the full distance again rather than only its remaining distance,
    so two calls of 5 could land anywhere, never reliably at 10. The fix: persist this request's own
    resolved `target_index` as an immutable `target` event, keyed by `request_id`, *before* either
    arm is touched; then advance each arm independently by `target_index` minus wherever *that arm*
    currently is (its own `paper_steps`, not a shared/outer count) -- so one arm finishing ahead of
    the other (or a crash between them) never causes the other to be skipped or double-advanced on
    retry. Idempotent by `request_id` (a retried or raced call with the same id returns the first
    attempt's own recorded result) and by persisted target (a retry after a partial crash resumes
    toward the exact same target, never a newly-recomputed one).

    M5-02 corrective pass, outstanding item 1: the whole function body now runs inside
    `_shadow_run_lock`, so a second process's `advance()` (same or different `request_id`) and any
    `close()` for this same `shadow_run_id` cannot interleave with this call's own
    read-current-position/advance boundary -- see that lock's own docstring."""
    if sessions < 1:
        raise Conflict("sessions must be at least 1")
    with _shadow_run_lock(services, shadow_run_id):
        with services.engine.connect() as c:
            created = _created(c, shadow_run_id)
            if created is None:
                raise NotFound(f"no shadow run {shadow_run_id}")
            if _closed(c, shadow_run_id) is not None:
                raise ShadowClosed(f"shadow run {shadow_run_id} is closed; it cannot be advanced")
            existing_step = (
                c.execute(
                    select(t.shadow_events)
                    .where(t.shadow_events.c.shadow_run_id == shadow_run_id)
                    .where(t.shadow_events.c.event == "step")
                    .where(t.shadow_events.c.request_id == request_id)
                )
                .mappings()
                .first()
            )
        if existing_step is not None:
            return {
                "shadow_run_id": shadow_run_id,
                "request_id": request_id,
                "sessions_requested": existing_step["sessions_requested"],
                "sessions_completed": existing_step["sessions_completed"],
                "already_recorded": True,
            }
        dataset_snapshot_id = created["dataset_snapshot_id"]
        champion_run_id, challenger_run_id = created["champion_run_id"], created["challenger_run_id"]
        _, data, _ = services.load(dataset_snapshot_id)
        calendar = data.sessions
        start_index = _window_start_index(data, created["window_start_session"])

        with store.write(services.engine) as c:
            existing_target = c.execute(
                select(t.shadow_events.c.detail_json)
                .where(t.shadow_events.c.shadow_run_id == shadow_run_id)
                .where(t.shadow_events.c.event == "target")
                .where(t.shadow_events.c.request_id == request_id)
            ).scalar()
            if existing_target is not None:
                target_index = json.loads(existing_target)["target_index"]
            else:
                last_session = c.execute(
                    select(t.shadow_steps.c.session)
                    .where(t.shadow_steps.c.shadow_run_id == shadow_run_id)
                    .order_by(t.shadow_steps.c.session.desc())
                    .limit(1)
                ).scalar()
                already_index = (
                    calendar.index(date.fromisoformat(last_session)) if last_session else start_index - 1
                )
                target_index = min(already_index + sessions, len(calendar) - 1)
                # Under `_shadow_run_lock`, no other `advance()` call for this `shadow_run_id` can
                # be running concurrently, so the `IntegrityError` branch below is now unreachable
                # in practice; it is kept as the same fail-closed, read-back-and-use-the-first-
                # writer's-value fallback as before, in case the lock is ever bypassed or this
                # function is ever called without it.
                try:
                    c.execute(
                        insert(t.shadow_events).values(
                            shadow_run_id=shadow_run_id,
                            trial_id=created["trial_id"],
                            event="target",
                            request_id=request_id,
                            detail_json=json.dumps({"target_index": target_index}),
                            actor=actor,
                            at=_now(),
                        )
                    )
                except IntegrityError:
                    concurrent_detail_json = c.execute(
                        select(t.shadow_events.c.detail_json)
                        .where(t.shadow_events.c.shadow_run_id == shadow_run_id)
                        .where(t.shadow_events.c.event == "target")
                        .where(t.shadow_events.c.request_id == request_id)
                    ).scalar()
                    assert concurrent_detail_json is not None, (
                        "uq_shadow_target_request guarantees a target row exists here"
                    )
                    target_index = json.loads(concurrent_detail_json)["target_index"]

        champion_services, challenger_services = _open_arm_pair(services, shadow_run_id, dataset_snapshot_id)
        arms = ((champion_services, champion_run_id), (challenger_services, challenger_run_id))
        for arm_services, run_id in arms:
            with arm_services.engine.connect() as c:
                done = [r["session"] for r in store.rows(c, t.paper_steps, run_id, "session")]
            current_index = calendar.index(date.fromisoformat(done[-1])) if done else start_index - 1
            remaining = target_index - current_index
            if remaining > 0:
                PaperService(arm_services).advance(run_id, remaining, actor)

        with champion_services.engine.connect() as cc, challenger_services.engine.connect() as gc:
            champion_val = {
                v["session"]: v for v in store.rows(cc, t.paper_valuations, champion_run_id, "session")
            }
            challenger_val = {
                v["session"]: v for v in store.rows(gc, t.paper_valuations, challenger_run_id, "session")
            }
            champion_risk_by_seq = {
                r["seq"]: r["to_state"] for r in cc.execute(select(t.risk_events)).mappings()
            }
            challenger_risk_by_seq = {
                r["seq"]: r["to_state"] for r in gc.execute(select(t.risk_events)).mappings()
            }

        # `shadow_steps` lives in the *outer* `services` database alongside `shadow_events`
        # (EL-044/EL-045) -- a cross-arm summary that, now that each arm has its own database, is
        # not naturally owned by either. Writing the new step rows and the "step" audit event in
        # one transaction here makes the whole batch atomic: a crash partway through never leaves
        # some sessions recorded without the event that marks this `request_id` as answered, or
        # vice versa.
        with services.engine.connect() as c:
            already_recorded = {
                r[0]
                for r in c.execute(
                    select(t.shadow_steps.c.session).where(t.shadow_steps.c.shadow_run_id == shadow_run_id)
                )
            }
        new_sessions = sorted((set(champion_val) & set(challenger_val)) - already_recorded)
        completed = 0
        with store.write(services.engine) as c:
            for session in new_sessions:
                champion_v, challenger_v = champion_val[session], challenger_val[session]
                try:
                    c.execute(
                        insert(t.shadow_steps).values(
                            shadow_run_id=shadow_run_id,
                            session=session,
                            champion_run_id=champion_run_id,
                            challenger_run_id=challenger_run_id,
                            champion_nav_paise=champion_v["nav_paise"],
                            challenger_nav_paise=challenger_v["nav_paise"],
                            champion_risk_state=champion_risk_by_seq.get(champion_v["risk_seq"], "RUNNING"),
                            challenger_risk_state=challenger_risk_by_seq.get(
                                challenger_v["risk_seq"], "RUNNING"
                            ),
                            at=_now(),
                        )
                    )
                    completed += 1
                except IntegrityError:
                    pass  # uq_shadow_steps_session: a concurrent/retried call already recorded this
            try:
                c.execute(
                    insert(t.shadow_events).values(
                        shadow_run_id=shadow_run_id,
                        trial_id=created["trial_id"],
                        event="step",
                        request_id=request_id,
                        sessions_requested=sessions,
                        sessions_completed=completed,
                        actor=actor,
                        at=_now(),
                    )
                )
            except IntegrityError as error:
                raise Conflict(
                    f"advance request {request_id} for shadow run {shadow_run_id} was already "
                    "recorded by a concurrent call"
                ) from error
        return {
            "shadow_run_id": shadow_run_id,
            "request_id": request_id,
            "sessions_requested": sessions,
            "sessions_completed": completed,
            "already_recorded": False,
        }


def close(services: Services, shadow_run_id: str, reason: str, *, actor: str) -> None:
    """Purely record-keeping: a closed shadow run can still be read, never advanced or closed
    again. Idempotent -- closing an already-closed run is a no-op, not an error.

    M5-02 corrective pass, outstanding item 1: runs under the same per-run `_shadow_run_lock` as
    `advance()`, so a `close()` call can never record `closed` while an `advance()` call for this
    same `shadow_run_id` is still mid-flight (and, symmetrically, an `advance()` call starting after
    a `close()` call always sees `closed` set, under the same lock, before it reads anything else)."""
    with _shadow_run_lock(services, shadow_run_id):
        with store.write(services.engine) as c:
            created = _created(c, shadow_run_id)
            if created is None:
                raise NotFound(f"no shadow run {shadow_run_id}")
            if _closed(c, shadow_run_id) is not None:
                return
            try:
                c.execute(
                    insert(t.shadow_events).values(
                        shadow_run_id=shadow_run_id,
                        trial_id=created["trial_id"],
                        event="closed",
                        reason=reason,
                        actor=actor,
                        at=_now(),
                    )
                )
            except IntegrityError:
                pass  # uq_shadow_closed: a concurrent close() already recorded the close


@dataclass(frozen=True)
class ShadowStepView:
    session: str
    champion_nav_paise: int
    challenger_nav_paise: int
    champion_risk_state: str
    challenger_risk_state: str


@dataclass(frozen=True)
class ShadowRun:
    shadow_run_id: str
    trial_id: str
    label: str
    champion_config_hash: str
    challenger_config_hash: str
    champion_run_id: str
    challenger_run_id: str
    gates_hash: str
    dataset_snapshot_id: str
    window_start_session: str
    code_hash: str
    validation_manifest_hash: str
    closed: bool
    close_reason: str | None
    steps: tuple[ShadowStepView, ...]
    # Point 6 of the M5-02 corrective pass: `steps` is a *session* count, not a review or decision
    # count -- the earlier UI compared `len(steps)` directly against D-10's 13-weekly-review/
    # 30-matured-decision proposal as if the units matched, when a weekly-review strategy can run
    # many sessions per review. These are each arm's own real counts, from that arm's own database,
    # never derived from the session count.
    champion_weekly_reviews: int
    challenger_weekly_reviews: int
    champion_matured_decisions: int
    challenger_matured_decisions: int
    champion_max_drawdown_pct: float
    challenger_max_drawdown_pct: float
    champion_turnover_ratio: float
    challenger_turnover_ratio: float


def _review_counts(connection: Any, run_id: str) -> tuple[int, int]:
    """(weekly reviews, matured decisions) for one arm's own run, counting distinct decision dates
    -- one weekly decision date is one observation, however many instruments it scored
    (docs/EVALUATION_PROTOCOL.md), the same definition `orchestration.backtest._matured_decisions`
    uses for the real evaluation pipeline."""
    reviewed = connection.execute(
        select(t.decisions.c.session).where(t.decisions.c.run_id == run_id).distinct()
    ).scalars().all()
    matured = connection.execute(
        select(t.decisions.c.session)
        .join(t.decision_outcomes, t.decision_outcomes.c.decision_id == t.decisions.c.decision_id)
        .where(t.decisions.c.run_id == run_id)
        .distinct()
    ).scalars().all()
    return len(reviewed), len(matured)


def _drawdown_and_turnover(connection: Any, run_id: str) -> tuple[float, float]:
    """(max drawdown %, turnover ratio) for one arm's own run, over whatever sessions this shadow
    run has advanced so far. Turnover is traded notional (buy + sell fills) divided by twice the
    arm's own mean NAV over the same sessions -- the fraction of the book turned over, never
    annualized (a shadow run's own elapsed time is not a fixed evaluation window)."""
    valuations = store.rows(connection, t.paper_valuations, run_id, "session")
    if not valuations:
        return 0.0, 0.0
    max_drawdown_pct = max(v["drawdown"] for v in valuations) * 100
    mean_nav = sum(v["nav_paise"] for v in valuations) / len(valuations)
    orders = connection.execute(select(t.paper_orders).where(t.paper_orders.c.run_id == run_id)).mappings()
    side_by_order = {r["order_id"]: r["side"] for r in orders}
    fills = connection.execute(select(t.order_events).where(t.order_events.c.run_id == run_id)).mappings()
    traded_notional = sum(
        f["filled"] * (f["price_paise"] or 0)
        for f in fills
        if side_by_order.get(f["order_id"]) in ("buy", "sell")
    )
    turnover_ratio = (traded_notional / (2 * mean_nav)) if mean_nav > 0 else 0.0
    return max_drawdown_pct, turnover_ratio


def list_runs(services: Services) -> list[dict[str, Any]]:
    """A pure, read-only summary of every shadow run's `created`/`closed` state -- never opens a
    shadow run's own isolated database (that is `read()`'s job, per run), so this stays cheap for
    a UI list view."""
    with services.engine.connect() as c:
        created_rows = {
            r["shadow_run_id"]: dict(r)
            for r in c.execute(select(t.shadow_events).where(t.shadow_events.c.event == "created")).mappings()
        }
        closed_ids = {
            r[0]
            for r in c.execute(
                select(t.shadow_events.c.shadow_run_id).where(t.shadow_events.c.event == "closed")
            )
        }
    return [
        {
            "shadow_run_id": run_id,
            "trial_id": row["trial_id"],
            "label": SIMULATED_SHADOW_LABEL,
            "challenger_config_hash": row["challenger_config_hash"],
            "dataset_snapshot_id": row["dataset_snapshot_id"],
            "window_start_session": row["window_start_session"],
            "closed": run_id in closed_ids,
            "created_at": row["at"],
        }
        for run_id, row in sorted(created_rows.items(), key=lambda kv: kv[1]["at"])
    ]


def read(services: Services, shadow_run_id: str) -> ShadowRun:
    """The read model a CLI/API/UI surface renders. `label` is always `SIMULATED_SHADOW_LABEL`;
    nothing that renders a `ShadowRun` may drop it. `shadow_steps` lives in the outer `services`
    database (EL-044/EL-045); the per-arm review/decision/drawdown/turnover figures (point 6) each
    come from that arm's own database, never derived from the session count."""
    with services.engine.connect() as c:
        created = _created(c, shadow_run_id)
        if created is None:
            raise NotFound(f"no shadow run {shadow_run_id}")
        closed = _closed(c, shadow_run_id)
        steps = [
            ShadowStepView(
                r["session"],
                r["champion_nav_paise"],
                r["challenger_nav_paise"],
                r["champion_risk_state"],
                r["challenger_risk_state"],
            )
            for r in c.execute(
                select(t.shadow_steps)
                .where(t.shadow_steps.c.shadow_run_id == shadow_run_id)
                .order_by(t.shadow_steps.c.session)
            ).mappings()
        ]
    dataset_snapshot_id = created["dataset_snapshot_id"]
    champion_services, challenger_services = _open_arm_pair(services, shadow_run_id, dataset_snapshot_id)
    champion_run_id, challenger_run_id = created["champion_run_id"], created["challenger_run_id"]
    with champion_services.engine.connect() as c:
        champion_weekly_reviews, champion_matured_decisions = _review_counts(c, champion_run_id)
        champion_max_drawdown_pct, champion_turnover_ratio = _drawdown_and_turnover(c, champion_run_id)
    with challenger_services.engine.connect() as c:
        challenger_weekly_reviews, challenger_matured_decisions = _review_counts(c, challenger_run_id)
        challenger_max_drawdown_pct, challenger_turnover_ratio = _drawdown_and_turnover(c, challenger_run_id)
    return ShadowRun(
        shadow_run_id,
        created["trial_id"],
        SIMULATED_SHADOW_LABEL,
        created["champion_config_hash"],
        created["challenger_config_hash"],
        created["champion_run_id"],
        created["challenger_run_id"],
        created["gates_hash"],
        created["dataset_snapshot_id"],
        created["window_start_session"],
        created["code_hash"],
        created["validation_manifest_hash"],
        closed is not None,
        closed["reason"] if closed else None,
        tuple(steps),
        champion_weekly_reviews,
        challenger_weekly_reviews,
        champion_matured_decisions,
        challenger_matured_decisions,
        champion_max_drawdown_pct,
        challenger_max_drawdown_pct,
        champion_turnover_ratio,
        challenger_turnover_ratio,
    )


def _rows(connection: Any, table: Any, run_id: str) -> list[str]:
    out = []
    for row in connection.execute(select(table).where(table.c.run_id == run_id)).mappings():
        clean = {k: v for k, v in row.items() if k not in _IGNORED_COLUMNS}
        out.append(canonical(clean))
    return sorted(out)


@dataclass(frozen=True)
class ShadowReproducibilityCheck:
    reproduced: bool
    reasons: tuple[str, ...]


def verify(
    services: Services,
    shadow_run_id: str,
    *,
    champion: StrategyConfig,
    policy: RiskPolicy,
    actor: str,
) -> ShadowReproducibilityCheck:
    """An independent, isolated-database reproduction of this shadow run's own champion and
    challenger arms, mirroring `trader.orchestration.integrity.verify_reproducibility`'s own
    isolated-rerun-and-compare design exactly: a brand-new, throwaway database -- never the shadow
    run's own persistent one -- replaying the same (dataset, strategy, policy, start session,
    sessions-advanced-so-far) inputs from scratch, then compared row for row. `champion`/`policy`
    are the live values this shadow run was started with, the same ones the caller passed to
    `start()`; the challenger is rebuilt from the trial's own registered hypothesis, never trusted
    from the shadow run's stored config.

    EL-046 (point 3 of the M5-02 corrective pass): the previous implementation counted
    `shadow_steps` against the *outer* `services` database, which always read zero rows (that
    table was only ever written to the per-shadow-run isolated database it shared with both arms),
    so this check returned `reproduced=True` trivially on every call, whether or not anything had
    actually been advanced. `shadow_steps` now lives in the outer database for real (EL-045), and
    each arm has its own separate database (point 5), so this function independently (a) compares
    every recorded step's NAV/risk state against what each arm's own live database actually holds
    right now -- catching a planted/tampered value in the summary row itself -- and (b) replays
    each arm *separately*, from scratch, in its own throwaway database, and compares it against
    that arm's own live one. Fails closed: a missing arm or a missing/mismatched step is reported,
    never silently treated as reproduced.

    M5-02 corrective pass, outstanding item 1 (missing-summary fail-closed check): an empty
    `shadow_steps` summary used to be trusted as "nothing advanced yet; trivially reproduced"
    unconditionally. But a crash between `advance()` finishing both arms' own `PaperService.advance`
    calls and that same call's own later, separate write of the `shadow_steps`/`step` summary rows
    (both still possible before this pass added the per-run lock, and -- for a crash strictly
    between those two stages within one still-running call -- possible even under it) leaves exactly
    that shape: both arms' own databases already hold advanced sessions, while the outer summary
    this function reads from is still empty. Trusting the empty summary there would silently treat
    an un-recorded, already-mutated arm as "nothing happened" instead of the missing-summary
    mismatch it actually is. So an empty summary is now itself checked against each arm's own
    `paper_steps` before being accepted as trivial."""
    with services.engine.connect() as c:
        created = _created(c, shadow_run_id)
        if created is None:
            raise NotFound(f"no shadow run {shadow_run_id}")
        step_rows = list(
            c.execute(
                select(t.shadow_steps)
                .where(t.shadow_steps.c.shadow_run_id == shadow_run_id)
                .order_by(t.shadow_steps.c.session)
            ).mappings()
        )
    dataset_snapshot_id = created["dataset_snapshot_id"]
    champion_run_id, challenger_run_id = created["champion_run_id"], created["challenger_run_id"]
    champion_services, challenger_services = _open_arm_pair(services, shadow_run_id, dataset_snapshot_id)

    if not step_rows:
        reasons: list[str] = []
        for arm, run_id, arm_services in (
            ("champion", champion_run_id, champion_services),
            ("challenger", challenger_run_id, challenger_services),
        ):
            with arm_services.engine.connect() as c:
                done = store.rows(c, t.paper_steps, run_id, "session")
            if done:
                reasons.append(
                    f"no shadow_steps summary has been recorded for this shadow run, but the {arm} "
                    f"arm has already advanced {len(done)} session(s) in its own database -- a "
                    "missing summary is not the same as nothing having happened"
                )
        if reasons:
            return ShadowReproducibilityCheck(False, tuple(reasons))
        return ShadowReproducibilityCheck(True, ())  # genuinely nothing advanced yet
    step_count = len(step_rows)
    with services.engine.connect() as c:
        registered = _registered(c, created["trial_id"])
    challenger = _rebuild_challenger(registered, champion)
    _, data, _ = services.load(dataset_snapshot_id)
    start_index = _window_start_index(data, created["window_start_session"])

    reasons = []
    with champion_services.engine.connect() as cc, challenger_services.engine.connect() as gc:
        champion_val = {
            v["session"]: v for v in store.rows(cc, t.paper_valuations, champion_run_id, "session")
        }
        challenger_val = {
            v["session"]: v for v in store.rows(gc, t.paper_valuations, challenger_run_id, "session")
        }
        champion_risk = {r["seq"]: r["to_state"] for r in cc.execute(select(t.risk_events)).mappings()}
        challenger_risk = {r["seq"]: r["to_state"] for r in gc.execute(select(t.risk_events)).mappings()}
    for row in step_rows:
        session = row["session"]
        champion_v, challenger_v = champion_val.get(session), challenger_val.get(session)
        if champion_v is None:
            reasons.append(
                f"session {session}: champion arm has no valuation in its own database for a "
                "recorded shadow step"
            )
            continue
        if challenger_v is None:
            reasons.append(
                f"session {session}: challenger arm has no valuation in its own database for a "
                "recorded shadow step"
            )
            continue
        if champion_v["nav_paise"] != row["champion_nav_paise"]:
            reasons.append(
                f"session {session}: recorded champion NAV does not match the champion arm's own "
                "live database"
            )
        if challenger_v["nav_paise"] != row["challenger_nav_paise"]:
            reasons.append(
                f"session {session}: recorded challenger NAV does not match the challenger arm's "
                "own live database"
            )
        if champion_risk.get(champion_v["risk_seq"], "RUNNING") != row["champion_risk_state"]:
            reasons.append(
                f"session {session}: recorded champion risk state does not match the champion "
                "arm's own live database"
            )
        if challenger_risk.get(challenger_v["risk_seq"], "RUNNING") != row["challenger_risk_state"]:
            reasons.append(
                f"session {session}: recorded challenger risk state does not match the challenger "
                "arm's own live database"
            )
    if reasons:
        return ShadowReproducibilityCheck(False, tuple(reasons))

    for arm, strategy, run_id, arm_services in (
        ("champion", champion, champion_run_id, champion_services),
        ("challenger", challenger, challenger_run_id, challenger_services),
    ):
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"edgeloop-shadow-verify-{arm}-"))
        (tmp_dir / "snapshots").symlink_to((services.data_dir / "snapshots").resolve())
        throwaway = Services(tmp_dir)
        _copy_snapshot_rows(services.engine, throwaway.engine, dataset_snapshot_id)
        isolated_run_id = PaperService(throwaway).create_run(
            dataset_snapshot_id, actor, strategy=strategy, policy=policy, start_index=start_index
        )
        if isolated_run_id != run_id:
            reasons.append(
                f"{arm} run id mismatch between this shadow run's own arm and an isolated rerun "
                "from the same registered inputs"
            )
            continue
        PaperService(throwaway).advance(isolated_run_id, step_count, actor)
        with arm_services.engine.connect() as original_c, throwaway.engine.connect() as isolated_c:
            for table in _COMPARED_TABLES:
                if _rows(original_c, table, run_id) != _rows(isolated_c, table, run_id):
                    reasons.append(
                        f"{table.name} differs between this shadow run's own {arm} arm and an "
                        "isolated, independent rerun from the same registered inputs"
                    )
    return ShadowReproducibilityCheck(not reasons, tuple(reasons))
