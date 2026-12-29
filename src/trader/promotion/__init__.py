"""M5-03/M5-04: human-approved promotion of a shadow run's challenger to champion, its rollback,
and a separate, explicit activation of the active champion in one new synthetic paper run.

`approve()` is deliberately strict: it requires the shadow run to be **closed** (`shadow.close()`
has been called) and **non-empty** (at least one recorded step), re-derives the trial's own
eligibility from scratch via `shadow.check_eligibility` -- never trusting a stored `"passed"` string
-- which independently re-checks the trial's generation is sealed, its holdout claim is genuine, its
backtest still reproduces, and its own recomputed metrics still clear the evaluation gates under the
correct Holm floor, and separately re-runs `shadow.verify`'s own isolated-rerun-and-compare over the
shadow run's recorded history itself (catching tampering in the shadow run's own steps, distinct from
the trial's backtest). Only after every one of those passes does it check that this shadow run's own
champion is not **stale** -- that it was built against whatever champion is *currently* active, not
an earlier one superseded by a promotion made since -- and write one new, atomic `promotion_events`
row. Any failure raises `Conflict` with the specific reason; nothing is written on a refusal.

Every promotion binds not just a config hash but the exact `paper_runs` row (and the shadow run whose
per-arm database holds it) that hash was computed from, for both the new champion and whatever it
replaces (migration 0010). This means `prior_champion_config_hash` is never `null` once a promotion
exists -- even the very first one resolves its own "prior" to the baseline champion's own already-
existing champion-arm run from that same shadow run, not an unresolvable placeholder.
`resolve_champion_strategy` re-derives the actual `StrategyConfig` from that pinned run and re-checks
its hash before returning it, so a tampered or corrupted `paper_runs` row is caught, not silently used.

`rollback()` reverts the most recent 'approved' promotion back to whatever champion that resolves to,
as one new, append-only event -- it never edits or deletes the promotion it reverses, and only the
single most recent, not-yet-rolled-back promotion may be rolled back, so the history stays one linear
chain rather than a tree of partial reversions.

`activate_in_new_paper_run()` is the separate, explicit human action this module's own prior version
deliberately did not build: resolving the currently active (or a named) promotion's exact strategy,
re-verifying its hash, and starting one new, ordinary, content-addressed `PaperService` run with it in
the shared `services` database. It never runs automatically from `approve()`, never edits or removes
any existing run, ledger row or risk state, and is additive only -- the same guarantee every other
`PaperService.create_run` call already has.

Only a human may call `approve`/`rollback`/`activate_in_new_paper_run` (`reviewed_by` must start with
`"human:"`, the same convention `experiments.record_review` already uses) -- CLAUDE.md invariant 5: no
auto-promotion, always bound to exact hashes, always a human's own explicit act, and promotion and
activation are themselves two separate such acts, never one. Nothing here can change a risk policy,
validator or gate (CLAUDE.md invariant 2): `approve`/`rollback` only ever write to `promotion_events`
(append-only, migrations 0009/0010); `activate_in_new_paper_run` only ever calls the same
`PaperService.create_run` every other caller in this codebase already uses, under whatever `RiskPolicy`
the caller passes in -- it does not read, construct, or relax one of its own. There is no code path
from this module to a live order of any kind (CLAUDE.md invariant 1).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, func, insert, select
from sqlalchemy.exc import IntegrityError

from trader import shadow
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.errors import Conflict, NotFound
from trader.orchestration import integrity
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services
from trader.paper import store
from trader.risk.policy import RiskPolicy
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import Gates


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _latest_event(connection: Connection) -> dict[str, Any] | None:
    row = (
        connection.execute(select(t.promotion_events).order_by(t.promotion_events.c.seq.desc()).limit(1))
        .mappings()
        .first()
    )
    return dict(row) if row else None


def current_champion_config_hash(connection: Connection) -> str | None:
    """None if no promotion has ever been approved. Every CLI/API command that loads a champion
    still loads it from its own configured strategy file regardless of what this returns (see this
    module's own docstring) -- this is a read model of the approval history, not a live pointer
    anything currently consults, unless it explicitly calls `resolve_champion_strategy` or
    `activate_in_new_paper_run` below."""
    row = _latest_event(connection)
    return row["new_champion_config_hash"] if row else None


def _already_promoted(connection: Connection, shadow_run_id: str) -> bool:
    row = connection.execute(
        select(t.promotion_events.c.seq)
        .where(t.promotion_events.c.shadow_run_id == shadow_run_id)
        .where(t.promotion_events.c.event == "approved")
    ).first()
    return row is not None


def _step_count(connection: Connection, shadow_run_id: str) -> int:
    return connection.execute(
        select(func.count())
        .select_from(t.shadow_steps)
        .where(t.shadow_steps.c.shadow_run_id == shadow_run_id)
    ).scalar_one()


def approve(
    services: Services,
    shadow_run_id: str,
    *,
    champion: StrategyConfig,
    policy: RiskPolicy,
    gates: Gates,
    reviewed_by: str,
    note: str,
) -> str:
    """Returns the new promotion's own id. Raises `NotFound` for an unknown shadow run, or
    `Conflict` (with the specific reason) for a non-human reviewer, a shadow run that is not closed,
    empty, not genuinely eligible right now, whose own recorded history no longer reproduces, that
    has already been promoted, or whose own champion baseline is stale (superseded by a promotion
    made since this shadow run was built)."""
    if not reviewed_by.startswith("human:"):
        raise Conflict("only a human may approve a promotion")
    with services.engine.connect() as c:
        created = shadow._created(c, shadow_run_id)
        if created is None:
            raise NotFound(f"no shadow run {shadow_run_id}")
        if _already_promoted(c, shadow_run_id):
            raise Conflict(f"shadow run {shadow_run_id} has already been promoted")
        if shadow._closed(c, shadow_run_id) is None:
            raise Conflict(
                f"shadow run {shadow_run_id} is not closed; only a closed shadow run may be promoted"
            )
        if _step_count(c, shadow_run_id) == 0:
            raise Conflict(
                f"shadow run {shadow_run_id} has no recorded steps; an empty shadow run carries no "
                "evidence to promote"
            )

    isolated = integrity.build_isolated_services(services, created["dataset_snapshot_id"])
    eligibility = shadow.check_eligibility(
        services,
        isolated,
        created["trial_id"],
        champion=champion,
        policy=policy,
        gates=gates,
        actor=reviewed_by,
    )
    if not eligibility.eligible:
        raise Conflict(
            f"trial {created['trial_id']} is not genuinely eligible right now: {eligibility.reason}"
        )
    verify_check = shadow.verify(services, shadow_run_id, champion=champion, policy=policy, actor=reviewed_by)
    if not verify_check.reproduced:
        raise Conflict(
            f"shadow run {shadow_run_id}'s own recorded history does not reproduce right now (stale "
            "or tampered): " + "; ".join(verify_check.reasons)
        )

    promotion_id = str(uuid.uuid4())
    with store.write(services.engine) as c:
        if _already_promoted(c, shadow_run_id):  # lost a race since the reads above
            raise Conflict(f"shadow run {shadow_run_id} has already been promoted")
        latest = _latest_event(c)
        if latest is None:
            prior_hash = created["champion_config_hash"]
            prior_run_id = created["champion_run_id"]
            prior_shadow_run_id = shadow_run_id
        else:
            prior_hash = latest["new_champion_config_hash"]
            prior_run_id = latest["new_resolved_run_id"]
            prior_shadow_run_id = latest["new_resolved_shadow_run_id"]
        if created["champion_config_hash"] != prior_hash:
            raise Conflict(
                f"stale champion: shadow run {shadow_run_id} was built against champion config "
                f"{created['champion_config_hash'][:12]}, but the currently active champion is "
                f"{(prior_hash or 'unresolved')[:12]} -- re-run the shadow against the current "
                "champion before approving it"
            )
        try:
            c.execute(
                insert(t.promotion_events).values(
                    promotion_id=promotion_id,
                    event="approved",
                    shadow_run_id=shadow_run_id,
                    trial_id=created["trial_id"],
                    prior_champion_config_hash=prior_hash,
                    prior_resolved_run_id=prior_run_id,
                    prior_resolved_shadow_run_id=prior_shadow_run_id,
                    new_champion_config_hash=created["challenger_config_hash"],
                    new_resolved_run_id=created["challenger_run_id"],
                    new_resolved_shadow_run_id=shadow_run_id,
                    policy_hash=created["policy_hash"],
                    gates_hash=created["gates_hash"],
                    dataset_snapshot_id=created["dataset_snapshot_id"],
                    validation_manifest_hash=created["validation_manifest_hash"],
                    reviewed_by=reviewed_by,
                    note=note,
                    at=_now(),
                )
            )
        except IntegrityError as error:
            raise Conflict(
                f"shadow run {shadow_run_id} was already promoted by a concurrent call "
                "(caught by the database's own unique index, not the earlier check)"
            ) from error
    return promotion_id


def rollback(services: Services, promotion_id: str, *, reviewed_by: str, reason: str) -> None:
    """Reverts `promotion_id` back to whatever champion it recorded as active immediately before
    it, as one new 'rolled_back' event -- never an edit of the 'approved' row it reverses. Raises
    `NotFound` for an unknown promotion, or `Conflict` for a non-human reviewer, a promotion already
    rolled back, or a promotion that is no longer the most recent one (only the single most recent,
    active promotion may be rolled back)."""
    if not reviewed_by.startswith("human:"):
        raise Conflict("only a human may roll back a promotion")
    with store.write(services.engine) as c:
        approved = (
            c.execute(
                select(t.promotion_events)
                .where(t.promotion_events.c.promotion_id == promotion_id)
                .where(t.promotion_events.c.event == "approved")
            )
            .mappings()
            .first()
        )
        if approved is None:
            raise NotFound(f"no approved promotion {promotion_id}")
        already_rolled_back = c.execute(
            select(t.promotion_events.c.seq)
            .where(t.promotion_events.c.promotion_id == promotion_id)
            .where(t.promotion_events.c.event == "rolled_back")
        ).first()
        if already_rolled_back is not None:
            raise Conflict(f"promotion {promotion_id} was already rolled back")
        latest = _latest_event(c)
        if latest is None or latest["promotion_id"] != promotion_id or latest["event"] != "approved":
            raise Conflict(
                f"promotion {promotion_id} is not the active (most recent) promotion; only the "
                "most recent promotion may be rolled back, so this history stays one linear chain"
            )
        try:
            c.execute(
                insert(t.promotion_events).values(
                    promotion_id=promotion_id,
                    event="rolled_back",
                    shadow_run_id=approved["shadow_run_id"],
                    trial_id=approved["trial_id"],
                    prior_champion_config_hash=approved["new_champion_config_hash"],
                    prior_resolved_run_id=approved["new_resolved_run_id"],
                    prior_resolved_shadow_run_id=approved["new_resolved_shadow_run_id"],
                    new_champion_config_hash=approved["prior_champion_config_hash"],
                    new_resolved_run_id=approved["prior_resolved_run_id"],
                    new_resolved_shadow_run_id=approved["prior_resolved_shadow_run_id"],
                    policy_hash=approved["policy_hash"],
                    gates_hash=approved["gates_hash"],
                    dataset_snapshot_id=approved["dataset_snapshot_id"],
                    validation_manifest_hash=approved["validation_manifest_hash"],
                    reviewed_by=reviewed_by,
                    note=reason,
                    at=_now(),
                )
            )
        except IntegrityError as error:
            raise Conflict(
                f"promotion {promotion_id} was already rolled back by a concurrent call "
                "(caught by the database's own unique index, not the earlier check)"
            ) from error


def list_events(services: Services) -> list[dict[str, Any]]:
    """The full, append-only promotion history, oldest first -- every approval and every
    rollback, never a folded or edited view."""
    with services.engine.connect() as c:
        rows = c.execute(select(t.promotion_events).order_by(t.promotion_events.c.seq)).mappings()
        return [dict(r) for r in rows]


def current_champion(services: Services) -> str | None:
    with services.engine.connect() as c:
        return current_champion_config_hash(c)


def resolve_champion_strategy(
    services: Services, *, promotion_id: str | None = None
) -> tuple[StrategyConfig, str]:
    """Returns `(strategy, config_hash)` for the currently active champion, or for whatever
    `promotion_id` itself most recently set (its 'approved' row, or its 'rolled_back' one if it was
    later reverted) if given. Re-derives the `StrategyConfig` from the exact `paper_runs` row this
    promotion pinned and re-checks its hash -- never a cached guess, and never trusted from the
    `promotion_events` row's own hash column alone. Raises `NotFound` if no promotion (matching
    `promotion_id`, or at all) exists, or `Conflict` if the pinned run cannot be found or its
    resolved strategy's hash no longer matches what was promoted (tampered or corrupted)."""
    with services.engine.connect() as c:
        if promotion_id is not None:
            found = (
                c.execute(
                    select(t.promotion_events)
                    .where(t.promotion_events.c.promotion_id == promotion_id)
                    .order_by(t.promotion_events.c.seq.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
            row = dict(found) if found else None
        else:
            row = _latest_event(c)
    if row is None:
        raise NotFound(
            f"no promotion {promotion_id}"
            if promotion_id is not None
            else "no promotion has ever been approved"
        )
    run_id, resolved_shadow_run_id = row["new_resolved_run_id"], row["new_resolved_shadow_run_id"]
    expected_hash = row["new_champion_config_hash"]
    if run_id is None or resolved_shadow_run_id is None or expected_hash is None:
        raise Conflict(
            f"promotion {row['promotion_id']} does not resolve to a run "
            "(a legacy row predating resolved-run tracking)"
        )
    with services.engine.connect() as c:
        shadow_created = shadow._created(c, resolved_shadow_run_id)
    if shadow_created is None:
        raise Conflict(f"shadow run {resolved_shadow_run_id} no longer exists; cannot resolve its own run")
    champion_services, challenger_services = shadow._open_arm_pair(
        services, resolved_shadow_run_id, shadow_created["dataset_snapshot_id"]
    )
    arm_services = (
        champion_services if run_id == shadow_created["champion_run_id"] else challenger_services
    )
    with arm_services.engine.connect() as c:
        config_json = c.execute(
            select(t.paper_runs.c.config_json).where(t.paper_runs.c.id == run_id)
        ).scalar()
    if config_json is None:
        raise Conflict(f"run {run_id} was not found in its own arm database; cannot resolve its strategy")
    strategy = StrategyConfig.model_validate(json.loads(config_json)["strategy"])
    actual_hash = sha256(canonical(strategy.model_dump()).encode())
    if actual_hash != expected_hash:
        raise Conflict(
            f"resolved strategy's own hash ({actual_hash[:12]}) does not match what was promoted "
            f"({expected_hash[:12]}) -- the pinned run's config has been tampered with or corrupted"
        )
    return strategy, actual_hash


def activate_in_new_paper_run(
    services: Services,
    *,
    reviewed_by: str,
    policy: RiskPolicy,
    promotion_id: str | None = None,
    starting_cash_paise: int = 100_000_000,
) -> str:
    """A separate, explicit human action from `approve()`: resolves and hash-verifies the currently
    active (or a named) promoted champion's exact `StrategyConfig`, then starts one new, ordinary,
    content-addressed `PaperService` run with it in the shared `services` database. Never runs
    automatically from `approve()`. Never edits or removes any existing run, ledger row or risk
    state -- `PaperService.create_run` is purely additive, the same guarantee every other caller of
    it already relies on. Raises `NotFound`/`Conflict` the same way `resolve_champion_strategy` does
    if there is nothing (eligible) to activate, or `Conflict` for a non-human reviewer."""
    if not reviewed_by.startswith("human:"):
        raise Conflict("only a human may activate a promoted champion in a new paper run")
    strategy, _ = resolve_champion_strategy(services, promotion_id=promotion_id)
    with services.engine.connect() as c:
        if promotion_id is not None:
            found = (
                c.execute(
                    select(t.promotion_events)
                    .where(t.promotion_events.c.promotion_id == promotion_id)
                    .order_by(t.promotion_events.c.seq.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
            row = dict(found) if found else None
        else:
            row = _latest_event(c)
    assert row is not None  # `resolve_champion_strategy` above already raised NotFound otherwise
    dataset_snapshot_id = row["dataset_snapshot_id"]
    return PaperService(services).create_run(
        dataset_snapshot_id,
        reviewed_by,
        strategy=strategy,
        policy=policy,
        starting_cash_paise=starting_cash_paise,
    )
