"""M4-04: the experiment (trial) log and the holdout registry.

Pure storage: every function here only reads and appends rows. A trial's lifecycle is a sequence of
rows sharing one `trial_id`, never an edit to an earlier one (`experiment_events` is append-only, like
`job_events`). The holdout registry (`holdout_windows`) is what stops a later trial in the same
lineage from re-scoring a locked evaluation window it, or a sibling trial, already consumed.

M5 Section 1 remediation adds:
- Sealing (`seal`/`is_sealed`, `generation_seals`): once a generation has been judged once, no
  further trial may be registered against it -- the family Holm's correction sees is locked before
  any trial's outcome is known, not just "whatever happened to be registered when someone first
  called `evaluate_generation`".
- `find_registered`/`has_running`: let a caller *resume* a trial an earlier, interrupted run
  registered but never backtested, instead of treating it as a duplicate and silently dropping it.
- `validate_window`: a pure, DB-free check that the Critic/tuning cutoff a generation's candidates
  were proposed from does not overlap the evaluation window itself, and that the window's own
  labels are already matured on the dataset's calendar -- registering a trial against either is
  leakage by construction, independent of anything `trader.orchestration.integrity` re-checks later.
- `window_reused` now detects an overlapping date range under the *same* lineage key, and also
  under a *different* lineage key sharing the same `champion_config_hash` -- closing the evasion of
  re-trying a spent window by shifting its dates slightly or registering under a new lineage alias.
  Neither check depends on `dataset_snapshot_id` matching, so a revised snapshot of the same
  underlying dates (a "snapshot revision") is caught the same way an exact repeat is.

A second review pass (0a1a3ca) adds, to `register`: `seed` and `gates_hash`
(`trader.validation.gates.gates_hash`), bound at registration -- before any result exists -- the
same way `champion_config_hash`/`policy_hash`/`window_fingerprint` already are, so
`verify_reproducibility` can catch a trial judged against a different evaluation-config file than
the one it was registered under, or a `running` row's `seed` edited after the fact.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

from sqlalchemy import Connection, insert, select, update
from sqlalchemy.exc import IntegrityError

from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.errors import Conflict

MAX_TRIALS_PER_GENERATION = 20

Verdict = Literal["passed", "rejected", "inconclusive", "abandoned"]


class GenerationBudgetExceeded(Conflict):
    pass


class DuplicateHypothesis(Conflict):
    pass


class GenerationSealed(Conflict):
    pass


class EvaluationWindowInvalid(Conflict):
    pass


def window_fingerprint(dataset_snapshot_id: str, window_start: str, window_end: str) -> str:
    return sha256(canonical([dataset_snapshot_id, window_start, window_end]).encode())


def trial_count(connection: Connection, generation_id: str) -> int:
    rows = connection.execute(
        select(t.experiment_events.c.trial_id)
        .where(t.experiment_events.c.generation_id == generation_id)
        .where(t.experiment_events.c.event == "registered")
        .distinct()
    )
    return len(list(rows))


_VERDICT_EVENTS = ("passed", "rejected", "inconclusive")


def recorded_verdicts(connection: Connection, generation_id: str) -> dict[str, dict[str, Any]]:
    """M5-06: the verdict row already recorded for each trial in this generation, if any.

    `evaluate_generation` is not safe to blindly re-run: `record_verdict` appends an
    `experiment_events` row *and* a `holdout_windows` row every time it is called, so a second
    call over a generation that was already judged -- a duplicate request, a retried worker, two
    workers racing on the same generation -- would double both a trial's audit history and its
    holdout consumption. Callers use this to skip a trial that already has a verdict rather than
    re-judging (and re-recording) it.
    """
    rows = connection.execute(
        select(t.experiment_events)
        .where(t.experiment_events.c.generation_id == generation_id)
        .where(t.experiment_events.c.event.in_(_VERDICT_EVENTS))
    ).mappings()
    return {r["trial_id"]: dict(r) for r in rows}


def is_duplicate(connection: Connection, generation_id: str, challenger_config_hash: str) -> bool:
    """A hypothesis already registered in this generation, win or lose, is not registered twice."""
    rows = connection.execute(
        select(t.experiment_events.c.trial_id)
        .where(t.experiment_events.c.generation_id == generation_id)
        .where(t.experiment_events.c.event == "registered")
        .where(t.experiment_events.c.challenger_config_hash == challenger_config_hash)
    )
    return rows.first() is not None


def window_reused(
    connection: Connection,
    lineage_key: str,
    champion_config_hash: str,
    window_start: str,
    window_end: str,
    *,
    exclude_generation: str,
) -> bool:
    """True once an *overlapping* window has been evaluated, for this lineage or this champion, in
    an *earlier* generation. Several trials judged together within the same generation share one
    window by design -- that is what the Holm correction across the family is for -- so this
    excludes the generation being judged.

    Checks an overlapping date range, not only an identical fingerprint: a later generation using a
    window shifted by a few sessions still re-uses most of the same locked observations. Checks the
    champion's own config hash as well as the caller-chosen `lineage_key`: a lineage label is free
    text, so a later generation could otherwise escape detection simply by registering under a new
    one while re-testing the same champion against the same (or an overlapping) window."""
    rows = connection.execute(
        select(t.holdout_windows)
        .where(t.holdout_windows.c.generation_id != exclude_generation)
        .where(
            (t.holdout_windows.c.lineage_key == lineage_key)
            | (t.holdout_windows.c.champion_config_hash == champion_config_hash)
        )
    ).mappings()
    for row in rows:
        stored_start, stored_end = row["window_start"], row["window_end"]
        if stored_start is None or stored_end is None:
            continue  # a row predating this column (defensive; no such row exists in practice)
        if stored_start <= window_end and window_start <= stored_end:
            return True
    return False


def validate_window(
    *,
    as_of: date,
    window_start: date,
    window_end: date,
    calendar: list[date],
    label_end_sessions: int,
) -> None:
    """D-08/EVALUATION_PROTOCOL.md's train/tune/test separation, enforced before registration, not
    only re-checked afterward: the Critic/tuning cutoff a generation's candidates were proposed
    from must be strictly before the evaluation window, and the window's own labels must already be
    matured on this dataset's calendar -- an unmatured label is not yet a real observation to test
    against. `label_end_sessions` is passed in rather than imported, so this storage-layer module
    never depends on `trader.validation` (`tests/security/test_boundaries.py`)."""
    if as_of >= window_start:
        raise EvaluationWindowInvalid(
            f"the Critic/tuning cutoff {as_of} is not strictly before the evaluation window start "
            f"{window_start}: the tuning period would include part of the evaluation window"
        )
    position = {s: i for i, s in enumerate(calendar)}
    if window_start not in position or window_end not in position:
        raise EvaluationWindowInvalid("window_start/window_end are not on this dataset's own calendar")
    end_index = position[window_end] + label_end_sessions
    if end_index >= len(calendar):
        raise EvaluationWindowInvalid(
            f"window_end {window_end}'s labels mature {label_end_sessions} sessions later, which "
            "runs off the end of this dataset's calendar -- the evaluation window's own labels are "
            "not yet matured"
        )


def is_sealed(connection: Connection, generation_id: str) -> bool:
    rows = connection.execute(
        select(t.generation_seals.c.generation_id).where(t.generation_seals.c.generation_id == generation_id)
    )
    return rows.first() is not None


def seal(connection: Connection, generation_id: str) -> None:
    """Idempotent: called at the start of every `evaluate_generation`, so the family Holm's
    correction sees is locked the first time a generation is judged, regardless of how many times
    `evaluate_generation` itself is later retried over the same (now sealed) generation."""
    try:
        connection.execute(
            insert(t.generation_seals).values(
                generation_id=generation_id, sealed_at=datetime.now(UTC).isoformat()
            )
        )
    except IntegrityError:
        pass  # already sealed -- not a conflict with anything this call is trying to do


def find_registered(connection: Connection, generation_id: str, challenger_config_hash: str) -> str | None:
    row = connection.execute(
        select(t.experiment_events.c.trial_id)
        .where(t.experiment_events.c.generation_id == generation_id)
        .where(t.experiment_events.c.event == "registered")
        .where(t.experiment_events.c.challenger_config_hash == challenger_config_hash)
    ).first()
    return row[0] if row else None


def has_running(connection: Connection, trial_id: str) -> bool:
    row = connection.execute(
        select(t.experiment_events.c.trial_id)
        .where(t.experiment_events.c.trial_id == trial_id)
        .where(t.experiment_events.c.event == "running")
    ).first()
    return row is not None


def register(
    connection: Connection,
    *,
    generation_id: str,
    hypothesis: dict[str, Any],
    finding_ids: list[str],
    dataset_snapshot_id: str,
    champion_config_hash: str,
    challenger_config_hash: str,
    policy_hash: str,
    source_revision: str,
    window_start: str,
    window_end: str,
    lineage_key: str,
    seed: int,
    gates_hash: str,
) -> str:
    """Registration is what creates a trial. It must happen before any out-of-sample result exists,
    so the generation's Holm denominator and the holdout registry both see it regardless of outcome.

    `is_duplicate` below is an early, cheap rejection for the common case; it is not what makes
    this race-safe. Two concurrent callers can both pass that check before either commits (M5-06:
    confirmed by a genuine two-thread race in `tests/integration/test_learning_loop_crash_recovery.py`),
    so the real guard is the write-lock bump immediately below (serialising this transaction against
    any other `register` call on the same database, the same idiom `trader.paper.store.write` uses)
    together with the database's own partial unique index (`uq_experiment_registered_dedup`,
    migration `0005`) on `(generation_id, challenger_config_hash)` among `registered` rows: the
    loser's insert below fails closed with an `IntegrityError`, caught and re-raised as the same
    `DuplicateHypothesis` the early check raises. The write-lock bump is also what makes the
    `MAX_TRIALS_PER_GENERATION` budget itself race-safe -- unlike duplicate detection, a budget
    overrun from several *distinct* configs racing in parallel has no uniqueness constraint to fall
    back on, so serialising the whole check-then-insert is the only guard for it."""
    connection.execute(update(t.write_lock).values(n=t.write_lock.c.n + 1))
    if is_sealed(connection, generation_id):
        raise GenerationSealed(
            f"generation {generation_id} was already evaluated; no further trial may join it"
        )
    if trial_count(connection, generation_id) >= MAX_TRIALS_PER_GENERATION:
        raise GenerationBudgetExceeded(
            f"generation {generation_id} already has {MAX_TRIALS_PER_GENERATION} trials"
        )
    if is_duplicate(connection, generation_id, challenger_config_hash):
        raise DuplicateHypothesis("this exact challenger configuration is already registered this generation")
    trial_id = str(uuid.uuid4())
    try:
        connection.execute(
            insert(t.experiment_events).values(
                trial_id=trial_id,
                generation_id=generation_id,
                event="registered",
                hypothesis_json=canonical(hypothesis),
                finding_ids_json=canonical(sorted(finding_ids)),
                dataset_snapshot_id=dataset_snapshot_id,
                champion_config_hash=champion_config_hash,
                challenger_config_hash=challenger_config_hash,
                policy_hash=policy_hash,
                source_revision=source_revision,
                window_start=window_start,
                window_end=window_end,
                lineage_key=lineage_key,
                window_fingerprint=window_fingerprint(dataset_snapshot_id, window_start, window_end),
                seed=seed,
                gates_hash=gates_hash,
                at=datetime.now(UTC).isoformat(),
            )
        )
    except IntegrityError as error:
        raise DuplicateHypothesis(
            "this exact challenger configuration is already registered this generation "
            "(caught by the database's own unique index, not the earlier check)"
        ) from error
    return trial_id


def record_running(
    connection: Connection, trial_id: str, generation_id: str, metrics: dict[str, Any]
) -> None:
    """The backtest has run; `metrics` carries what `evaluate_generation` needs (paired daily
    differences, guardrail figures) to judge this trial once the whole generation is in."""
    connection.execute(
        insert(t.experiment_events).values(
            trial_id=trial_id,
            generation_id=generation_id,
            event="running",
            metrics_json=canonical(metrics),
            at=datetime.now(UTC).isoformat(),
        )
    )


def record_verdict(
    connection: Connection,
    trial_id: str,
    generation_id: str,
    verdict: Verdict,
    *,
    failed_gates: list[str],
    metrics: dict[str, Any],
) -> tuple[Verdict, list[str]]:
    """M5 Section 1 hardening, finding 3: `window_reused` and the verdict/holdout insert below must
    be one atomic unit, not two separate round trips -- a caller that checked `window_reused`
    itself first, in its own transaction, then called this function afterward left a window open
    between the two in which a *different*, concurrently-evaluating generation over an overlapping
    window could pass its own, equally stale `window_reused` check (neither has written its
    `holdout_windows` row yet) and also proceed to claim the same evidence. The write-lock bump
    below -- the same idiom `register` already uses for its own check-then-insert -- forces every
    concurrent `record_verdict` call to run one at a time: whichever commits first makes its
    `holdout_windows` row visible to every later caller's own `window_reused` check here, so at
    most one generation's trial can ever claim a given (lineage, overlapping-window) pair, however
    many generations race to evaluate it. `verdict`/`failed_gates` are the caller's own pre-holdout
    decision; this function may still downgrade them (to "inconclusive", appending "window_reused")
    if the atomic re-check below finds the window already claimed, and returns whichever verdict
    and failed-gates list actually got persisted so the caller's own report matches exactly."""
    connection.execute(update(t.write_lock).values(n=t.write_lock.c.n + 1))
    row = (
        connection.execute(
            select(t.experiment_events)
            .where(t.experiment_events.c.trial_id == trial_id)
            .where(t.experiment_events.c.event == "registered")
        )
        .mappings()
        .one()
    )
    if (
        row["lineage_key"]
        and row["window_fingerprint"]
        and window_reused(
            connection,
            row["lineage_key"],
            row["champion_config_hash"],
            row["window_start"],
            row["window_end"],
            exclude_generation=generation_id,
        )
    ):
        verdict, failed_gates = "inconclusive", [*failed_gates, "window_reused"]
    try:
        connection.execute(
            insert(t.experiment_events).values(
                trial_id=trial_id,
                generation_id=generation_id,
                event=verdict,
                failed_gates_json=canonical(failed_gates),
                metrics_json=canonical(metrics),
                at=datetime.now(UTC).isoformat(),
            )
        )
    except IntegrityError as error:
        raise Conflict(
            f"trial {trial_id} already has a terminal verdict; a second one was refused by the "
            "database's own unique index rather than silently recorded alongside it"
        ) from error
    if row["lineage_key"] and row["window_fingerprint"]:
        connection.execute(
            insert(t.holdout_windows).values(
                lineage_key=row["lineage_key"],
                window_fingerprint=row["window_fingerprint"],
                trial_id=trial_id,
                generation_id=generation_id,
                outcome=verdict,
                at=datetime.now(UTC).isoformat(),
                champion_config_hash=row["champion_config_hash"],
                window_start=row["window_start"],
                window_end=row["window_end"],
            )
        )
    return verdict, failed_gates


def record_abandoned(connection: Connection, trial_id: str, generation_id: str, reason: str) -> None:
    connection.execute(
        insert(t.experiment_events).values(
            trial_id=trial_id,
            generation_id=generation_id,
            event="abandoned",
            review_note=reason,
            at=datetime.now(UTC).isoformat(),
        )
    )


def record_review(
    connection: Connection, trial_id: str, generation_id: str, reviewed_by: str, note: str
) -> None:
    if not reviewed_by.startswith("human:"):
        raise Conflict("only a human may record a review")
    connection.execute(
        insert(t.experiment_events).values(
            trial_id=trial_id,
            generation_id=generation_id,
            event="reviewed",
            reviewed_by=reviewed_by,
            review_note=note,
            at=datetime.now(UTC).isoformat(),
        )
    )


_TERMINAL = ("passed", "rejected", "inconclusive", "abandoned")


def status(connection: Connection, trial_id: str) -> dict[str, Any]:
    """The trial's full event history, folded: its registration plus the latest terminal event
    (and any later human review), never an edited row."""
    events = list(
        connection.execute(
            select(t.experiment_events)
            .where(t.experiment_events.c.trial_id == trial_id)
            .order_by(t.experiment_events.c.seq)
        ).mappings()
    )
    if not events:
        raise ValueError(f"unknown trial: {trial_id}")
    registered = next(dict(e) for e in events if e["event"] == "registered")
    terminal = next((dict(e) for e in reversed(events) if e["event"] in _TERMINAL), None)
    review = next((dict(e) for e in reversed(events) if e["event"] == "reviewed"), None)
    return {
        "trial_id": trial_id,
        "generation_id": registered["generation_id"],
        "status": terminal["event"] if terminal else "running" if len(events) > 1 else "registered",
        "hypothesis": registered["hypothesis_json"],
        "finding_ids": registered["finding_ids_json"],
        "champion_config_hash": registered["champion_config_hash"],
        "challenger_config_hash": registered["challenger_config_hash"],
        "window_start": registered["window_start"],
        "window_end": registered["window_end"],
        "metrics": terminal["metrics_json"] if terminal else None,
        "failed_gates": terminal["failed_gates_json"] if terminal else None,
        "registered_at": registered["at"],
        "decided_at": terminal["at"] if terminal else None,
        "reviewed_by": review["reviewed_by"] if review else None,
        "review_note": review["review_note"] if review else None,
    }


def list_trials(connection: Connection, generation_id: str | None = None) -> list[dict[str, Any]]:
    query = select(t.experiment_events.c.trial_id).where(t.experiment_events.c.event == "registered")
    if generation_id is not None:
        query = query.where(t.experiment_events.c.generation_id == generation_id)
    ids = [r for (r,) in connection.execute(query.order_by(t.experiment_events.c.at))]
    return [status(connection, trial_id) for trial_id in ids]
