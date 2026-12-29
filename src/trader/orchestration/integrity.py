"""M5-01 (EL-030, expanded for M5 Section 1): real per-trial reproducibility and leakage checks
for the Validator.

`evaluate_generation` used to pass `reproduced=True` and `leakage_findings=0` into every `Metrics`
on the strength of the pipeline's own architecture (point-in-time feature resolution, deterministic
config hashing) -- never independently re-checked for an individual trial. This module does the
re-check, across every provenance surface a trial depends on:

- `verify_reproducibility` rejects an incomplete manifest outright (a required registration field
  missing), rebuilds the trial's champion/challenger `StrategyConfig` from its stored `hypothesis`
  and the live champion, confirms the rebuilt configs hash to exactly the values registered for
  this trial, checks the registered `policy_hash` against the live policy and `source_revision`
  against this process's own git revision (reported, not itself a hard equality gate: code
  legitimately changes between generations, and a code change is what the `run_id` mismatch below
  actually catches), independently recomputes the window's holdout fingerprint from its own
  `(dataset_snapshot_id, window_start, window_end)` (this system's train/tune/test separation: a
  trial's "test window" is the fingerprint `trader.experiments.window_reused` locks, and tampering
  with the stored fingerprint without tampering with the dates it was computed from is caught
  here), then re-runs the backtest **in a brand-new, isolated database** built from scratch for
  this check alone (`build_isolated_services`) -- never the database the original trial's rows already
  live in. Reading those rows back out of the *same* database (the previous shape of this check)
  is not an independent reproduction: `PaperService.create_run` is content-addressed, so a
  same-database "rerun" against an identical config is a cache hit that returns the original rows
  untouched, even if the original computation had a real bug. The isolated rerun is compared,
  row for row (`_compare_run`), against the original run's own decisions, orders, fills,
  valuations, ledger entries and risk events -- across all four arms (champion/challenger, base and
  stress cost), not only the daily-return series this module used to compare on its own. A genuine
  reproduction must also land on the exact `run_id` registered for the trial (a second, structural
  signal that nothing silently drifted, since `run_id` is itself content-addressed over the
  dataset, config and code). Every failure returns a specific, human-readable reason instead of a
  bare boolean, so a validator (or this module's own caller) can show *why* a trial failed closed
  rather than only that it did.
- `scan_leakage` re-derives, directly from the dataset snapshot's own bars (not by trusting
  `trader.data.universe`'s own cutoff filtering), whether any decision in the challenger's run used
  a bar for its own instrument and session that was not yet available at that session's cutoff. It
  catches the shape `docs/EXPERIMENT_DESIGN.md`'s C-LEAK candidate exercises -- a decision keyed to
  a bar that could not have been seen yet. EL-031 (a leak introduced through a stale cross-session
  *lookback* inside `features/build.py` itself, rather than the decision's own current-session bar)
  was, before 2026-12-28, mitigated only structurally, never independently re-checked: every bar
  `features.build.compute` reads, lookback included, goes through `MarketIndex.visible_bar`'s own
  cutoff gate (confirmed by direct reading of `features/build.py`), so a not-yet-available lookback
  bar cannot change a feature's result under the code as it stands today -- but nothing independently
  re-derived this per trial, the way `scan_leakage`/`scan_label_maturity` do for their own surfaces.
  `scan_feature_provenance` closes that specific gap for rule-based decisions: it re-derives
  `mom_126_5`, `trend_100`, `vol_60` and the session's `regime_on` index directly from the dataset
  snapshot's own bars and corporate actions, in code that never calls `features.build.compute` or
  `data.universe.MarketIndex`, and compares the result to what each decision's own `detail_json`
  actually stored -- including excluded (`BLOCKED`) candidates, whose stored feature values still
  feed a ranking or a regime reading if the production code's own cutoff gate ever regressed. This
  is a bounded, rule-strategy-only mitigation: `StrategyConfig` is the only decision path in this
  codebase today, so "every feature a decision depends on" and "every feature `features/build.py`
  computes" are the same set. It does **not** close any ML training/forecast provenance gap --
  there is no fitted model, scaler or forecast pipeline in this codebase to independently re-derive
  yet, and this module makes no claim about one. See `tests/unit/test_feature_provenance.py` for
  the planted-defect regressions and `BUGS.md`/`docs/M5_03_READINESS.md` §1 for what remains open
  (feature-level provenance for any future learned-model decision path, which this does not cover).
- `scan_label_maturity` independently re-derives, from the same dataset snapshot, whether every
  matured `decision_outcomes` row for the run used a label horizon that was actually visible by its
  own `available_at` -- the labels a backtest's forward-return figure is built from are themselves
  a point-in-time surface distinct from the decision-time bars `scan_leakage` checks, and this
  system's own label maturation (`trader.paper.engine._mature`) could in principle drift from its
  own bookkeeping without `scan_leakage` ever noticing.

A second review pass (0a1a3ca), finding 2 ("trustworthy validation"): `verify_reproducibility` now
also (a) rejects a manifest missing `seed` or `gates_hash` the same way it already rejected one
missing `champion_config_hash`; (b) checks the registered `gates_hash` against
`trader.validation.gates.gates_hash(gates)` for the live gates object, and the registered `seed`
against the trial's own stored metrics, so a trial cannot be registered under one evaluation
configuration and judged under another, and a `running` row's `seed` cannot be edited after the
fact without being caught; (c) compares *every* arm (base and stress, both champion and
challenger), not only the base pair, plus `risk_violations` and `matured_decisions`, against the
original run's own live rows -- the same-database, content-addressed cache hit this re-derivation
is (once its run id matches what was registered) makes this a tamper check on the *stored metrics
record itself*, not a reproducibility check (`isolated_result` below is what that is for); every
arm's daily returns are also checked for a non-finite value, failing closed rather than letting a
`nan` silently clear a guardrail comparison downstream; and (d) returns the isolated rerun's own
`WindowResult` on `ReproducibilityCheck.isolated` -- the only arm metrics, risk audit and matured-
decision count `evaluate_generation` does not merely trust from a stored record, since it is
computed from scratch, from this trial's registered inputs, in a database that has never seen any
of this trial's own rows.

Not applicable to rule-only candidates, stated explicitly rather than silently skipped: there is no
fitted preprocessing stage (no scaler, encoder or imputer is fit to data) and no learned model
version to audit, because `StrategyConfig` is a deterministic set of rule parameters, not a model
artifact -- its entire "model-version provenance" is exactly the config-hash check above. This
changes the day a learned model (M3's registry) re-enters a candidate's decision path; until then
there is nothing further to independently re-derive on that axis.

Lives in `orchestration`, not `validation`: it re-runs `backtest.run_window`, and the module
boundary test (`tests/security/test_boundaries.py`) forbids `validation` importing `orchestration`.
"""

from __future__ import annotations

import json
import math
import statistics
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Table, insert, select
from sqlalchemy.engine import Connection

from trader import experiments, researcher
from trader.data.snapshot import canonical, sha256
from trader.db import schema as t
from trader.domain import DECISION_CUTOFF_UTC, Dataset, cutoff_for
from trader.orchestration import backtest
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services, source_revision
from trader.risk.policy import RiskPolicy
from trader.scout.eligibility import Eligibility
from trader.signals.baseline import StrategyConfig
from trader.validation.gates import Gates, gates_hash
from trader.validation.protocol import LABEL_END_SESSIONS

_REQUIRED_FIELDS = (
    "hypothesis",
    "champion_config_hash",
    "challenger_config_hash",
    "window_start",
    "window_end",
    "seed",
    "gates_hash",
)

# Compared verbatim except for these: `seq`/`at` are database/wall-clock artefacts of *when* and
# *in what order* a row happened to be inserted into a particular database, never part of what the
# engine actually decided. `run_id` is compared separately (it is identical by construction between
# the original and an isolated rerun whenever everything else matches, since it is itself
# content-addressed over the dataset/config/code -- including it in the row-by-row diff would just
# repeat that one check once per row instead of once overall). `risk_seq` (`paper_valuations` only)
# is a pointer into the *database's* global `risk_events.seq` autoincrement -- "last risk event
# seen, so a rebaseline applies exactly once" (`trader.paper.model`) -- not a business output: an
# isolated rerun's database has a different history of risk events ahead of this run than the
# original database does, so this column legitimately differs even when every actual decision,
# holding and valuation is identical. `trader.orchestration.paper_views` already excludes it from
# its own row comparisons the same way (`skip = {"at", "seq", "risk_seq"}`); this list had not
# picked that up, which made every genuinely reproducible run across more than one database
# history fail closed on a false "paper_valuations differs" finding.
_IGNORED_COLUMNS = ("seq", "at", "run_id", "risk_seq")
_COMPARED_TABLES: tuple[Table, ...] = (
    t.decisions,
    t.decision_outcomes,
    t.paper_orders,
    t.order_events,
    t.paper_valuations,
    t.risk_events,
    t.paper_ledger,
)


@dataclass(frozen=True)
class ReproducibilityCheck:
    reproduced: bool
    challenger_run_id: str | None  # set even on failure once a backtest was actually run
    reasons: tuple[str, ...]  # non-empty exactly when reproduced is False
    # M5 Section 1 hardening, finding 2: the isolated rerun's own `WindowResult`, set whenever that
    # rerun actually executed (even on failure) -- the only arm metrics, risk audit and matured-
    # decision count this process does not merely trust from a stored record. `evaluate_generation`
    # uses this, not `stored_metrics`, as the actual input to `trader.validation.gates.evaluate`.
    isolated: backtest.WindowResult | None = None
    # The window's length in sessions, independently derived from the registered window dates
    # against this dataset's own calendar -- never from a stored, potentially edited count.
    window_sessions: int | None = None
    # EL-031 corrective pass, finding 3 (coverage): the *original* (non-isolated) run ids for the
    # other three arms, so a caller scanning feature provenance can cover champion and challenger,
    # base and stressed -- not only `challenger_run_id`'s base arm. `None` until the original
    # backtest has actually run (the same point `challenger_run_id` itself becomes meaningful).
    champion_run_id: str | None = None
    champion_stress_run_id: str | None = None
    challenger_stress_run_id: str | None = None


def _fail(
    reason: str,
    *,
    run_id: str | None = None,
    isolated: backtest.WindowResult | None = None,
    window_sessions: int | None = None,
) -> ReproducibilityCheck:
    return ReproducibilityCheck(False, run_id, (reason,), isolated, window_sessions)


def build_isolated_services(original: Services, dataset_snapshot_id: str) -> Services:
    """A brand-new database, migrated from scratch, so the rerun this module uses to verify a
    trial cannot possibly read back the very rows it is trying to independently confirm -- the
    failure mode a same-database "rerun" has (a content-addressed cache hit returns the original
    rows untouched, whatever they say). Reuses the original `data_dir`'s `snapshots/` files
    directly: that is the dataset's own immutable, content-addressed input, the fixed thing being
    verified *against*, not the computed output under test, so reading the same bytes is not a
    reproduction shortcut. Copies across only the three small provenance rows (`snapshots`,
    `providers`, `rights_policies`) `Services.load` needs to resolve that dataset id.

    Callers share one of these across every trial in one `evaluate_generation` call (not one per
    trial): the champion arm is identical across a generation's trials, and this database's own
    content-addressing lets it reuse that one isolated champion computation the same way the
    original database does, rather than recomputing it from scratch per trial. This does not
    weaken the isolation this function exists for -- the database still never contains, and never
    reads, any row from the *original* run being verified; it only avoids redundant work *within*
    one independent verification pass."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="edgeloop-isolated-rerun-"))
    (tmp_dir / "snapshots").symlink_to((original.data_dir / "snapshots").resolve())
    isolated = Services(tmp_dir)
    with original.engine.connect() as source, isolated.engine.begin() as dest:
        snapshot_row = dict(
            source.execute(select(t.snapshots).where(t.snapshots.c.id == dataset_snapshot_id))
            .mappings()
            .one()
        )
        provider_id, rights_policy_id = snapshot_row["provider_id"], snapshot_row["rights_policy_id"]
        if not dest.execute(select(t.providers.c.id).where(t.providers.c.id == provider_id)).first():
            provider_row = dict(
                source.execute(select(t.providers).where(t.providers.c.id == provider_id)).mappings().one()
            )
            dest.execute(insert(t.providers).values(**provider_row))
        if not dest.execute(
            select(t.rights_policies.c.id).where(t.rights_policies.c.id == rights_policy_id)
        ).first():
            policy_row = dict(
                source.execute(
                    select(t.rights_policies).where(t.rights_policies.c.id == rights_policy_id)
                )
                .mappings()
                .one()
            )
            dest.execute(insert(t.rights_policies).values(**policy_row))
        dest.execute(insert(t.snapshots).values(**snapshot_row))
    return isolated


def _rows(connection: Connection, table: Table, run_id: str) -> list[str]:
    """Every row for this run in this table, with the non-deterministic columns stripped, each
    serialised to one canonical JSON string -- comparable by value as a multiset, independent of
    whatever order either database happened to return them in."""
    out = []
    for row in connection.execute(select(table).where(table.c.run_id == run_id)).mappings():
        clean = {k: v for k, v in row.items() if k not in _IGNORED_COLUMNS}
        out.append(canonical(clean))
    return sorted(out)


def _compare_run(
    original: Connection, isolated: Connection, original_run_id: str, isolated_run_id: str
) -> list[str]:
    reasons = []
    for table in _COMPARED_TABLES:
        original_rows = _rows(original, table, original_run_id)
        isolated_rows = _rows(isolated, table, isolated_run_id)
        if original_rows != isolated_rows:
            reasons.append(
                f"{table.name} differs between the original run and an isolated, independent "
                f"rerun from the same registered inputs ({len(original_rows)} vs {len(isolated_rows)} "
                "rows, or matching counts with different content)"
            )
    return reasons


def verify_reproducibility(
    services: Services,
    isolated: Services,
    data: Dataset,
    *,
    dataset_snapshot_id: str,
    actor: str,
    champion: StrategyConfig,
    policy: RiskPolicy,
    gates: Gates,
    registered: dict[str, Any],
    stored_metrics: dict[str, Any],
) -> ReproducibilityCheck:
    """`isolated` is a database built by `build_isolated_services`, shared by the caller across
    every trial in one `evaluate_generation` call -- this function never creates or tears it down;
    the caller owns its lifecycle, since it outlives any single trial's check."""
    missing = [f for f in _REQUIRED_FIELDS if registered.get(f) is None]
    if missing:
        return _fail(f"incomplete manifest: missing required registration field(s) {missing}")

    hypothesis_row: dict[str, Any] = dict(registered["hypothesis"])
    try:
        hypothesis = researcher.Hypothesis(
            **{**hypothesis_row, "evidence": tuple(hypothesis_row["evidence"])}
        )
        challenger = hypothesis.candidate(champion)
    except (TypeError, KeyError, researcher.BoundsExceeded) as error:
        # Not a trial this module can reconstruct (e.g. a fixture with a malformed hypothesis) --
        # fail closed rather than guess.
        return _fail(f"malformed hypothesis: cannot reconstruct a Hypothesis ({error})")

    champion_hash = sha256(canonical(champion.model_dump()).encode())
    challenger_hash = sha256(canonical(challenger.model_dump()).encode())
    if champion_hash != registered["champion_config_hash"]:
        return _fail(
            "champion_config_hash mismatch: the live champion does not hash to the value "
            "registered for this trial"
        )
    if challenger_hash != registered["challenger_config_hash"]:
        return _fail(
            "challenger_config_hash mismatch: rebuilding the trial's hypothesis against the live "
            "champion does not hash to the value registered for this trial"
        )
    registered_policy_hash = registered.get("policy_hash")
    if registered_policy_hash is not None and policy.hash != registered_policy_hash:
        return _fail(
            "policy_hash mismatch: the live risk policy does not hash to the value registered for "
            "this trial -- the risk limits this trial was judged against have changed"
        )
    registered_gates_hash = registered["gates_hash"]
    if gates_hash(gates) != registered_gates_hash:
        return _fail(
            "gates_hash mismatch: the gates this trial is being judged against do not hash to the "
            "value registered for this trial -- it was registered under a different evaluation "
            "configuration than the one it is now being judged by"
        )
    if registered["seed"] != stored_metrics.get("seed"):
        return _fail(
            "seed mismatch: the seed registered for this trial (before any result existed) does "
            "not match the seed recorded in its stored metrics -- the stored metrics were edited "
            "after the trial ran, or never matched what was registered"
        )

    window_start, window_end = str(registered["window_start"]), str(registered["window_end"])
    stored_fingerprint = registered.get("window_fingerprint")
    if stored_fingerprint is not None:
        recomputed_fingerprint = experiments.window_fingerprint(dataset_snapshot_id, window_start, window_end)
        if recomputed_fingerprint != stored_fingerprint:
            return _fail(
                "window_fingerprint mismatch: the registered holdout fingerprint does not match "
                "one independently recomputed from this trial's own dataset/window dates -- the "
                "train/tune/test separation this fingerprint enforces cannot be trusted"
            )

    try:
        start_index = data.sessions.index(date.fromisoformat(window_start))
        end_index = data.sessions.index(date.fromisoformat(window_end))
    except ValueError:
        return _fail("window_start/window_end do not align to this dataset snapshot's session calendar")
    sessions = end_index - start_index + 1
    if sessions <= 0:
        return _fail("window_end is not after window_start on this dataset snapshot's session calendar")

    reasons: list[str] = []
    registered_revision = registered.get("source_revision")
    if not registered_revision:
        reasons.append("missing source_revision: this trial's manifest never recorded what code produced it")
    elif registered_revision != source_revision():
        reasons.append(
            f"source_revision changed: registered as {registered_revision!r}, this process is "
            f"running {source_revision()!r} -- a legitimate code change between generations shows "
            "up here for the record; it is not by itself treated as non-reproduction (a genuine "
            "code change would instead surface as a run_id or row-content mismatch below)"
        )

    original_paper = PaperService(services)
    result = backtest.run_window(
        original_paper,
        dataset_snapshot_id,
        actor,
        champion=champion,
        challenger=challenger,
        policy=policy,
        start_index=start_index,
        sessions=sessions,
    )
    registered_run_id = stored_metrics.get("challenger_run_id")
    if registered_run_id is not None and result.challenger_run_id != registered_run_id:
        reasons.append(
            "challenger_run_id mismatch: re-deriving this trial's backtest id from its registered, "
            "immutable inputs produced a different content-addressed run than the one recorded "
            "when the trial was registered -- some input silently drifted since then, even though "
            "the champion/challenger config hashes above still matched"
        )

    isolated_result = backtest.run_window(
        PaperService(isolated),
        dataset_snapshot_id,
        actor,
        champion=champion,
        challenger=challenger,
        policy=policy,
        start_index=start_index,
        sessions=sessions,
    )
    pairs = (
        (result.champion_run_id, isolated_result.champion_run_id),
        (result.challenger_run_id, isolated_result.challenger_run_id),
        (result.champion_stress_run_id, isolated_result.champion_stress_run_id),
        (result.challenger_stress_run_id, isolated_result.challenger_stress_run_id),
    )
    with services.engine.connect() as original_c, isolated.engine.connect() as isolated_c:
        for original_run_id, isolated_run_id in pairs:
            if original_run_id != isolated_run_id:
                reasons.append(
                    f"run id mismatch between the original run ({original_run_id}) and an "
                    f"isolated, independent rerun from the same registered inputs "
                    f"({isolated_run_id}) -- the content-addressed ids should be identical"
                )
                continue
            reasons += _compare_run(original_c, isolated_c, original_run_id, isolated_run_id)

    # M5 Section 1 hardening, finding 2: `result` is a same-database, content-addressed cache hit
    # once its run ids match what was registered -- it always reflects exactly what is actually in
    # this run's own rows, live, right now. Comparing it against `stored_metrics` therefore is not
    # a reproducibility check (that is what `isolated_result` below is for); it is a tamper check
    # on the stored record itself -- the only way these two could ever disagree is if the `running`
    # row's `metrics_json` was edited after it was written, independent of whatever the real rows
    # say. Every field `trader.validation.metrics.compute` reads is covered, not only the base
    # daily returns a prior pass checked.
    for arm_name, live, stored_raw in (
        ("champion_base", result.champion_base, stored_metrics.get("champion_base")),
        ("challenger_base", result.challenger_base, stored_metrics.get("challenger_base")),
        ("champion_stress", result.champion_stress, stored_metrics.get("champion_stress")),
        ("challenger_stress", result.challenger_stress, stored_metrics.get("challenger_stress")),
    ):
        if stored_raw is None or live.daily_returns != tuple(stored_raw.get("daily_returns", ())):
            reasons.append(
                f"{arm_name} daily returns do not match: recomputing this trial's backtest from "
                "its registered inputs produced a different result than what was stored when the "
                "trial was registered"
            )
        elif not all(math.isfinite(x) for x in live.daily_returns):
            reasons.append(
                f"{arm_name} daily returns include a non-finite value -- the computation itself "
                "cannot be trusted, whatever a gate comparison involving it would otherwise say"
            )
    if result.risk_violations != stored_metrics.get("risk_violations"):
        reasons.append(
            "risk_violations do not match: recomputing this trial's risk audit from its "
            "registered inputs produced a different count than what was stored when the trial "
            "was registered"
        )
    if result.matured_decisions != stored_metrics.get("matured_decisions"):
        reasons.append(
            "matured_decisions do not match: recomputing this trial's matured-decision count from "
            "its registered inputs produced a different count than what was stored when the "
            "trial was registered"
        )
    if reasons:
        return ReproducibilityCheck(
            False, result.challenger_run_id, tuple(reasons), isolated_result, sessions,
            champion_run_id=result.champion_run_id,
            champion_stress_run_id=result.champion_stress_run_id,
            challenger_stress_run_id=result.challenger_stress_run_id,
        )  # fmt: skip
    return ReproducibilityCheck(
        True, result.challenger_run_id, (), isolated_result, sessions,
        champion_run_id=result.champion_run_id,
        champion_stress_run_id=result.champion_stress_run_id,
        challenger_stress_run_id=result.challenger_stress_run_id,
    )  # fmt: skip


@dataclass(frozen=True)
class _IndependentFeatures:
    """The subset of `features.build.Features` this module independently re-derives: the fields a
    decision's own `detail_json` stores (`mom_126_5`, `trend_100`, `vol_60`), the 100-session
    relative path `regime_on`'s index is built from, and the inputs `scout.eligibility.
    reason_not_eligible` itself needs (`history`, `missing_recent`, `max_abs_move_5`,
    `last_close_paise`, `adv20_paise`) so membership/eligibility can be independently
    reconstructed too (EL-031 corrective pass, finding 3), not merely trusted from a decision's own
    stored `action`/`reason_code`. Deliberately not the full `Features` dataclass -- this is a
    separate re-derivation, not a reuse of the production type. `ret_5`, `ret_20`, `dd_126`,
    `adv_ratio` are *not* re-derived here (out of coverage, documented in `scan_feature_provenance`
    below): `decide()` never stores them in `detail_json`, so there is no persisted evidence for
    this module to check them against."""

    mom_126_5: float | None
    trend_100: float | None
    vol_60: float | None
    path_100: tuple[float, ...] | None  # None unless all 100 sessions are visible and gap-free
    history: int
    missing_recent: int
    max_abs_move_5: float | None
    last_close_paise: int  # the raw (unadjusted) close, matching `Features.last_close_paise`
    adv20_paise: int


def _el031_visible_close(
    raw_bars: dict[date, Any], session: date, decision: date, cutoff: datetime
) -> float | None:
    """A from-scratch point-in-time gate: re-expresses `MarketIndex.visible_bar`'s own rule
    (`session <= decision` and `available_at <= cutoff`) without calling it, over a plain
    `{session: Bar}` mapping built directly from `Dataset.bars` -- never via `MarketIndex`."""
    bar = raw_bars.get(session)
    if bar is None or session > decision or bar.available_at > cutoff:
        return None
    return float(bar.close)


def _el031_adjusted_close(
    raw_bars: dict[date, Any],
    raw_closes_by_session: dict[date, float],
    instrument_actions: list[Any],
    session: date,
    decision: date,
    cutoff: datetime,
) -> float | None:
    """Independent back-adjustment: for `session`, multiplies the raw close by every action on
    this instrument whose `ex_date` is strictly after `session` and that was itself knowable by
    `decision`'s own cutoff (`ex_date <= decision` and `available_at <= cutoff`) -- a future-dated
    or not-yet-announced corporate action contributes no factor at all, exactly like a late bar.

    Computed per-session by direct definition (scan every action against this one session's date),
    not by `MarketIndex.adjusted_closes`'s single reverse-accumulating pass over the whole series --
    a structurally different algorithm reaching the same documented spec (domain.CorporateAction),
    so a bug confined to one implementation does not silently reproduce in the other.
    """
    raw_close = _el031_visible_close(raw_bars, session, decision, cutoff)
    if raw_close is None:
        return None
    factor = 1.0
    for action in instrument_actions:
        if action.type.value == "delisting":
            continue
        if not (action.ex_date <= decision and action.available_at <= cutoff):
            continue  # not yet knowable by this decision's cutoff -- never applied
        if action.ex_date <= session:
            continue  # only actions strictly after this session back-adjust it
        if action.type.value == "dividend":
            # EL-031 corrective pass, finding 1: the reference close must be the latest
            # *cutoff-visible* cum-dividend bar, not merely the latest raw bar on record -- a prior
            # session's bar that has itself not yet been published by this decision's own cutoff
            # (a late-arriving or restated close) is no more knowable than the dividend action
            # itself, so it cannot be used either. Falls further back, session by session, to the
            # latest one that genuinely is visible; `None` if no such session exists at all.
            reference_session = max(
                (
                    s
                    for s in raw_bars
                    if s < action.ex_date
                    and _el031_visible_close(raw_bars, s, decision, cutoff) is not None
                ),
                default=None,
            )
            if reference_session is None:
                continue  # no cutoff-visible cum-dividend close exists to compute a factor against
            factor *= max(0.0, 1 - action.cash_paise / raw_closes_by_session[reference_session])
        else:
            factor *= action.ratio_den / action.ratio_num
    return raw_close * factor


def _el031_recompute(data: Dataset, instrument_id: str, decision: date) -> _IndependentFeatures | None:
    """Re-derives `mom_126_5`, `trend_100`, `vol_60` and the regime index's own `path_100` directly
    from `data.bars`/`data.actions` -- never by calling `features.build.compute`,
    `data.universe.MarketIndex.visible_bar`, or `MarketIndex.adjusted_closes`. Returns `None` only
    when `decision` itself has no visible current-session bar, mirroring `compute()`'s own
    None-return contract (EL-016) so a missing-bar session is never confused with a computable-but-
    missing-window one.

    CLAUDE.md invariant 3 ("never fill missing data with zero"): every window below requires every
    session in it to resolve to a real, cutoff-visible, adjusted close -- one gap anywhere in the
    window makes the whole window `None`/NaN here, exactly as `features/build.py`'s own
    `closes_window`/`daily_returns` do, never silently shortened or zero-filled.
    """
    cutoff = datetime.combine(decision, DECISION_CUTOFF_UTC)
    raw_bars = {b.session: b for b in data.bars if b.instrument_id == instrument_id}
    if _el031_visible_close(raw_bars, decision, decision, cutoff) is None:
        return None
    sessions = [s for s in data.sessions if s <= decision]
    instrument_actions = [a for a in data.actions if a.instrument_id == instrument_id]
    raw_closes_by_session = {s: float(b.close) for s, b in raw_bars.items()}

    def adjusted(session: date) -> float | None:
        return _el031_adjusted_close(
            raw_bars, raw_closes_by_session, instrument_actions, session, decision, cutoff
        )

    def window(n: int) -> list[float] | None:
        if len(sessions) < n:
            return None
        values = [adjusted(s) for s in sessions[-n:]]
        return None if any(v is None for v in values) else values  # type: ignore[return-value]

    def at(n: int) -> float | None:
        if len(sessions) <= n:
            return None
        return adjusted(sessions[-1 - n])

    today = adjusted(decision)
    assert today is not None  # guaranteed by the None-return check above
    at5, at126 = at(5), at(126)
    mom_126_5 = at5 / at126 - 1 if at5 is not None and at126 is not None and at126 != 0 else None
    window100 = window(100)
    trend_100 = today / (sum(window100) / len(window100)) - 1 if window100 else None
    window61 = window(61)
    vol_60 = None
    if window61:
        returns60 = [b / a - 1 for a, b in zip(window61, window61[1:], strict=False)]
        mean_r = sum(returns60) / len(returns60)
        variance = sum((r - mean_r) ** 2 for r in returns60) / (len(returns60) - 1)
        vol_60 = math.sqrt(variance) * math.sqrt(252)
    path_100 = tuple(c / today for c in window100) if window100 else None

    # Eligibility inputs (finding 3): `history`/`missing_recent` count *visible-bar* sessions
    # (raw availability, before any corporate-action adjustment), exactly as `Features.history`/
    # `missing_recent` do over `market.adjusted_closes`'s own returned series.
    history = sum(1 for s in sessions if _el031_visible_close(raw_bars, s, decision, cutoff) is not None)
    recent = sessions[-5:]
    missing_recent = sum(1 for s in recent if _el031_visible_close(raw_bars, s, decision, cutoff) is None)
    window6 = window(6)
    max_abs_move_5 = (
        max(abs(b / a - 1) for a, b in zip(window6, window6[1:], strict=False)) if window6 else None
    )
    last_close_paise = raw_bars[decision].close  # the decision's own raw bar; guaranteed present above

    def raw_visible_bar(s: date) -> Any | None:
        bar = raw_bars.get(s)
        return None if bar is None or s > decision or bar.available_at > cutoff else bar

    bars60 = [raw_visible_bar(s) for s in sessions[-60:]]
    traded20_window = bars60[-20:]
    traded20 = (
        None
        if any(b is None for b in traded20_window)
        else [b.close * b.volume for b in traded20_window]  # type: ignore[union-attr]
    )
    adv20_paise = int(statistics.median(traded20)) if traded20 else 0

    return _IndependentFeatures(
        mom_126_5, trend_100, vol_60, path_100, history, missing_recent, max_abs_move_5,
        last_close_paise, adv20_paise,
    )  # fmt: skip


def _el031_universe_members(data: Dataset, session: date, cutoff: datetime) -> set[str]:
    """Independently re-derives `MarketIndex.members()`'s own rule -- which instruments were
    actually in the tradeable universe for `session`, as of `cutoff` -- directly from
    `Dataset.membership`/`Dataset.actions`, never by calling `MarketIndex`. EL-031 corrective
    pass, finding 3: used so `scan_feature_provenance`'s regime cohort and per-row eligibility
    re-check are built from the dataset's own raw membership events, not from whether a decision
    happened to be stored as `BLOCKED`/`EXIT`."""
    state: dict[str, bool] = {}
    for event in sorted(data.membership, key=lambda e: (e.effective_date, e.available_at)):
        if event.effective_date <= session and event.available_at <= cutoff:
            state[event.instrument_id] = event.change == "add"
    delisted = {
        a.instrument_id
        for a in data.actions
        if a.type.value == "delisting" and a.ex_date <= session and a.available_at <= cutoff
    }
    return {iid for iid, member in state.items() if member and iid not in delisted}


def _el031_reason_not_eligible(features: _IndependentFeatures, rules: Eligibility) -> str | None:
    """Independently re-derives `scout.eligibility.reason_not_eligible`'s own rule, applied to this
    module's *own* independently-recomputed inputs rather than the production `Features` object --
    never by calling that function. Same reason-code vocabulary and check order as the production
    rule, so a decision's own stored `reason_code` (when `action == 'BLOCKED'`) can be compared
    against it directly."""
    if features.history < rules.min_history:
        return "INSUFFICIENT_HISTORY"
    if features.missing_recent:
        return "MISSING_RECENT_BARS"
    if features.max_abs_move_5 is not None and features.max_abs_move_5 > rules.max_move:
        return "UNEXPLAINED_JUMP"
    if features.last_close_paise < rules.min_price_paise:
        return "PRICE_TOO_LOW"
    if features.adv20_paise < rules.min_adv20_paise:
        return "ILLIQUID"
    return None


# EL-031's own documented limitation (see this module's docstring and BUGS.md): the tolerance a
# genuinely-independent re-derivation must accept before flagging a mismatch is itself a real
# design decision, not a mechanical fact -- too tight, and float-summation-order differences
# between this module's own loop and `features/build.py`'s `statistics.fmean`/`statistics.stdev`
# produce false findings on every trial; too loose, and a real planted defect (a wrong calendar
# offset is usually a change of several percent, not a rounding error) stops being caught.
def _el031_values_match(stored: float | None, independent: float | None) -> bool:
    """True when `stored` (from a decision's own `detail_json`, `None` meaning explicitly missing)
    and `independent` (this module's own from-scratch recomputation, `None` meaning the same) count
    as the same feature value for provenance purposes.

    Presence/absence never matches a real number either way -- a feature that is missing on one
    side and present on the other is always a finding on its own, regardless of what the present
    side's number is; CLAUDE.md invariant 3 ("never fill missing data with zero") makes "missing"
    a distinct, load-bearing state here, not an edge case of "close to zero." A non-finite present
    value (`NaN`/`inf` -- never legitimate on either side; `features/build.py` itself stores `None`
    in `detail_json` whenever its own computation is not finite, so a finite-typed float reaching
    here that is not actually finite is itself a defect) is treated as a mismatch, never silently
    coerced to "missing" or compared numerically.

    `rel_tol=1e-10, abs_tol=1e-12`: tight enough that the planted defects in
    `tests/unit/test_feature_provenance.py` -- a wrong calendar offset, a leaked late bar, a leaked
    future corporate action, each moving a feature by at least a percent -- are many orders of
    magnitude outside this tolerance and are always caught; loose enough to absorb only genuine
    summation-order noise between this module's plain-Python loop and `statistics.fmean`/
    `statistics.stdev`, which for the short, bounded windows these features use (60-126 terms) is
    many orders of magnitude smaller than that. This tolerance is not widened merely to make a test
    pass -- a test that only passes with a wider tolerance means the two computations do not
    actually agree, which is itself a finding to investigate, not a reason to loosen the gate.
    """
    if stored is None or independent is None:
        return stored is None and independent is None
    if not math.isfinite(stored) or not math.isfinite(independent):
        return False
    return math.isclose(stored, independent, rel_tol=1e-10, abs_tol=1e-12)


_EL031_MISSING = object()  # a sentinel: a `detail_json` key that is wholly absent, never a real value


def scan_feature_provenance(
    connection: Connection, data: Dataset, run_id: str, eligibility: Eligibility
) -> list[str]:
    """EL-031: independently re-derives, directly from the dataset snapshot's own bars, corporate
    actions, and membership events, every decision's own stored `mom_126_5`/`trend_100`/`vol_60`
    ranking inputs, its own membership/eligibility exclusion (`BLOCKED`/`reason_code`), and the
    `regime_on` boolean its session's eligible cohort produced -- never by calling
    `features.build.compute`, `data.universe.MarketIndex`, or `scout.eligibility`, and never by
    re-running the production pipeline and comparing outputs (a same-code "replay" reproduces a
    bug inside the shared code identically every time; only a separately-written re-derivation
    from the raw inputs can catch one). Scans every decision for this run, excluded (`BLOCKED`)
    candidates included, since their stored feature values are exactly the ones that would
    silently change a ranking or a regime reading if the feature builder's own point-in-time
    discipline ever broke -- not only the already-chosen names.

    EL-031 corrective pass, finding 3 (coverage): the eligible cohort `regime_on` is checked
    against is built from this module's own independent membership/eligibility reconstruction
    (`_el031_universe_members`, `_el031_reason_not_eligible`), never by trusting a decision's own
    stored `action == 'BLOCKED'` label -- a mislabelled exclusion would otherwise silently escape
    detection by feeding (or wrongly excluding) the regime index unchecked. Each row's own stored
    exclusion is itself independently re-checked against this reconstruction and reported if they
    disagree -- distinguishing, per `trader.signals.baseline.decide`'s own two distinct exclusion
    paths, a current member that failed eligibility (always stored `BLOCKED`) from an instrument
    that is simply no longer a universe member at all (valid only as `EXIT`/`'NOT_IN_UNIVERSE'` for
    a position still held when it dropped out -- never `BLOCKED`, which `decide()` only ever emits
    for a name still `in members`). The final EL-031 corrective pass's own earlier version of this
    check conflated the two and would have wrongly flagged every ordinary `EXIT`/`NOT_IN_UNIVERSE`
    row as "should have been excluded".

    Final EL-031 pass: also independently reconstructs the *expected decision cohort* itself for
    each session -- every independently-derived universe member, plus every instrument genuinely
    held entering that session, per `paper_valuations.holdings_json` for this same `run_id`/
    `session` (written by the ledger/valuation layer, never by `decide()` or this module) -- and
    compares it against the set of instrument ids that actually received a decision row. A
    candidate the real pipeline silently dropped before calling `decide()` would otherwise leave no
    trace at all: no row to check, no wrong value to catch, and a regime index quietly computed
    over a smaller cohort than it should have been. `paper_valuations` not existing at all for a
    `run_id` (the isolated rerun does not always populate it identically, or a caller scans a
    champion/stress arm this module has not been exercised against before) is treated as missing
    required evidence for the held-side check specifically, reported once per session, rather than
    silently skipped or treated as "nothing held".

    Fails closed, and distinguishes *why* a comparison failed: a `detail_json` key that is wholly
    absent (`_EL031_MISSING`) is reported as missing required evidence, distinct from a key that is
    present but explicitly `null` (a legitimate "feature is missing" value under CLAUDE.md
    invariant 3, compared via `_el031_values_match`'s own `None` handling) -- the two are never
    conflated into one finding category.

    Out of coverage, stated plainly (not independently re-derived here): `ret_5`, `ret_20`,
    `dd_126`, `adv_ratio` -- `decide()` never writes them into `detail_json`, so there is no
    persisted evidence for this module to check them against; and anything about a fitted model,
    scaler, or forecast pipeline, since `StrategyConfig` is the only decision path this codebase
    has and there is no learned-model path yet to re-derive.
    """
    rows = list(
        connection.execute(
            select(
                t.decisions.c.decision_id,
                t.decisions.c.instrument_id,
                t.decisions.c.session,
                t.decisions.c.action,
                t.decisions.c.reason_code,
                t.decisions.c.detail_json,
            ).where(t.decisions.c.run_id == run_id)
        ).mappings()
    )
    by_session: dict[date, list[dict[str, Any]]] = {}
    for mapping in rows:
        by_session.setdefault(date.fromisoformat(mapping["session"]), []).append(dict(mapping))

    findings: list[str] = []
    for session, session_rows in by_session.items():
        cutoff = datetime.combine(session, DECISION_CUTOFF_UTC)
        members = _el031_universe_members(data, session, cutoff)

        # Final EL-031 pass: the expected decision cohort is every independently-derived universe
        # member, plus every instrument genuinely held entering this session (from
        # `paper_valuations`, never from `decide()`'s own output) -- a candidate silently dropped
        # before `decide()` even ran would otherwise leave no decision row at all to check, and
        # would simply vanish from the regime cohort unnoticed.
        valuation_row = (
            connection.execute(
                select(t.paper_valuations.c.holdings_json).where(
                    t.paper_valuations.c.run_id == run_id, t.paper_valuations.c.session == str(session)
                )
            )
            .mappings()
            .first()
        )
        if valuation_row is None:
            findings.append(
                f"session {session}: missing required evidence -- no paper_valuations row for this "
                "run/session, cannot independently reconstruct which instruments were held entering it"
            )
            held_instruments: set[str] = set()
        else:
            held_instruments = {
                iid for iid, shares in json.loads(valuation_row["holdings_json"]).items() if shares
            }
        actual_instruments = {row["instrument_id"] for row in session_rows}
        missing_rows = (members | held_instruments) - actual_instruments
        if missing_rows:
            findings.append(
                f"session {session}: missing decision row(s) for {sorted(missing_rows)} -- an "
                "independently-derived universe member or held position has no decision row at all "
                "this session, which would silently drop it from the regime index and/or the cohort "
                "available to be ranked, with no stored value left to compare and catch"
            )

        eligible_paths: list[tuple[float, ...]] = []
        regime_claims: set[bool] = set()
        for row in session_rows:
            detail = json.loads(row["detail_json"])
            independent = _el031_recompute(data, row["instrument_id"], session)
            label = f"{row['decision_id']} ({row['instrument_id']} on {session})"

            names = ("mom_126_5", "trend_100", "vol_60")
            stored_raw = {name: detail.get(name, _EL031_MISSING) for name in names}
            any_present = any(v is not _EL031_MISSING for v in stored_raw.values())
            all_present = all(v is not _EL031_MISSING for v in stored_raw.values())
            if any_present and not all_present:
                findings.append(
                    f"{label}: incomplete evidence -- detail_json has some but not all of "
                    f"{names}, which decide() always writes together; this is malformed evidence, "
                    "not a legitimate missing-feature case"
                )
            elif independent is None:
                if any_present:
                    findings.append(
                        f"{label}: decision stored feature values, but an independent "
                        "recomputation from the dataset's own bars found no visible "
                        "current-session bar for this instrument/session"
                    )
            elif not any_present:
                findings.append(
                    f"{label}: an independent recomputation found a visible current-session bar "
                    "and computable feature values, but the decision's own detail_json stored none"
                )
            else:
                for name, indep_value in (
                    ("mom_126_5", independent.mom_126_5),
                    ("trend_100", independent.trend_100),
                    ("vol_60", independent.vol_60),
                ):
                    stored_value = stored_raw[name]
                    if stored_value is _EL031_MISSING:
                        findings.append(
                            f"{label}: {name} missing required evidence -- detail_json has no "
                            f"{name} key at all (distinct from an explicit null)"
                        )
                    elif not _el031_values_match(stored_value, indep_value):
                        findings.append(
                            f"{label}: {name} mismatch -- decision stored {stored_value!r}, an "
                            f"independent recomputation from the dataset's own bars got {indep_value!r}"
                        )

            # Independent membership/eligibility, never the stored action/reason_code.
            if row["instrument_id"] not in members:
                independent_reason: str | None = "NOT_IN_UNIVERSE"
            elif independent is None:
                independent_reason = "NO_CURRENT_BAR"
            else:
                independent_reason = _el031_reason_not_eligible(independent, eligibility)
            stored_action = row["action"]
            not_in_universe = independent_reason == "NOT_IN_UNIVERSE"
            member_excluded = independent_reason is not None and not not_in_universe
            if independent_reason is None and stored_action == "BLOCKED":
                findings.append(
                    f"{label}: stored BLOCKED/{row['reason_code']!r}, but an independent "
                    "reconstruction of membership and eligibility from the dataset's own raw "
                    "inputs found this instrument eligible this session"
                )
            elif member_excluded and stored_action != "BLOCKED":
                findings.append(
                    f"{label}: stored action {stored_action!r} (not BLOCKED), but an independent "
                    f"reconstruction found a current member that should have been excluded "
                    f"({independent_reason!r})"
                )
            elif member_excluded and independent_reason != row["reason_code"]:
                findings.append(
                    f"{label}: reason_code mismatch -- decision stored BLOCKED/{row['reason_code']!r}, "
                    f"an independent reconstruction got {independent_reason!r}"
                )
            elif not_in_universe and stored_action != "EXIT":
                findings.append(
                    f"{label}: an independent reconstruction found this instrument is no longer a "
                    f"universe member, which is only ever valid as EXIT/'NOT_IN_UNIVERSE' for a held "
                    f"position -- decision stored action {stored_action!r} instead"
                )
            elif not_in_universe and row["reason_code"] != "NOT_IN_UNIVERSE":
                findings.append(
                    f"{label}: reason_code mismatch -- decision stored EXIT/{row['reason_code']!r} for "
                    "an instrument an independent reconstruction found is no longer a universe member, "
                    "expected EXIT/'NOT_IN_UNIVERSE'"
                )

            if independent_reason is None and independent is not None and independent.path_100 is not None:
                eligible_paths.append(independent.path_100)
            if "regime_on" not in detail:
                findings.append(f"{label}: missing required evidence -- detail_json has no regime_on key")
            else:
                regime_claims.add(bool(detail["regime_on"]))
        if regime_claims:
            index = (
                [sum(column) / len(column) for column in zip(*eligible_paths, strict=True)]
                if eligible_paths
                else []
            )
            recomputed_regime = bool(index) and index[-1] > sum(index) / len(index)
            if regime_claims != {recomputed_regime}:
                findings.append(
                    f"session {session}: regime_on mismatch -- decisions this session claim "
                    f"{sorted(regime_claims)}, an independent recomputation of the eligible cohort's "
                    f"own 100-session index got {recomputed_regime}"
                )
    return findings


def scan_leakage(connection: Connection, data: Dataset, run_id: str) -> list[str]:
    bars = {(b.instrument_id, b.session): b for b in data.bars}
    rows = connection.execute(select(t.decisions).where(t.decisions.c.run_id == run_id)).mappings()
    findings = []
    for row in rows:
        session = date.fromisoformat(row["session"])
        bar = bars.get((row["instrument_id"], session))
        if bar is not None and bar.available_at > cutoff_for(session):
            findings.append(
                f"{row['decision_id']}: bar for {row['instrument_id']} on {session} was not "
                f"available until {bar.available_at}, after that session's own cutoff"
            )
    return findings


def scan_label_maturity(connection: Connection, data: Dataset, run_id: str) -> list[str]:
    """Independently re-derives, from the dataset snapshot's own bars and session calendar, that
    every matured outcome for this run really did wait the full `LABEL_END_SESSIONS` horizon past
    its decision session, and that the bar its label was priced from was not used before that bar's
    own `available_at` permitted it -- a second, independent point-in-time surface from the
    decision-time bars `scan_leakage` checks."""
    bars = {(b.instrument_id, b.session): b for b in data.bars}
    session_index = {s: i for i, s in enumerate(data.sessions)}
    rows = connection.execute(
        select(t.decisions.c.decision_id, t.decisions.c.instrument_id, t.decisions.c.session)
        .select_from(
            t.decisions.join(
                t.decision_outcomes, t.decision_outcomes.c.decision_id == t.decisions.c.decision_id
            )
        )
        .where(t.decisions.c.run_id == run_id)
    ).mappings()
    outcomes = {
        r["decision_id"]: r
        for r in connection.execute(
            select(t.decision_outcomes).where(t.decision_outcomes.c.run_id == run_id)
        ).mappings()
    }
    findings = []
    for row in rows:
        outcome = outcomes.get(row["decision_id"])
        if outcome is None:
            continue
        decided = date.fromisoformat(row["session"])
        if decided not in session_index:
            findings.append(
                f"{row['decision_id']}: decision session {decided} is not on this snapshot's calendar"
            )
            continue
        end_idx = session_index[decided] + LABEL_END_SESSIONS
        if end_idx >= len(data.sessions):
            findings.append(
                f"{row['decision_id']}: matured {LABEL_END_SESSIONS} sessions past {decided}, which "
                "runs off the end of this dataset snapshot's calendar"
            )
            continue
        label_bar = bars.get((row["instrument_id"], data.sessions[end_idx]))
        recorded_session = date.fromisoformat(outcome["recorded_session"])
        if label_bar is None:
            findings.append(
                f"{row['decision_id']}: no bar for {row['instrument_id']} on the label session "
                f"{data.sessions[end_idx]} that its forward return claims to be priced from"
            )
            continue
        if label_bar.available_at.isoformat() != outcome["available_at"]:
            findings.append(
                f"{row['decision_id']}: outcome available_at {outcome['available_at']} does not match "
                f"the label bar's own available_at {label_bar.available_at.isoformat()}"
            )
        if label_bar.available_at > cutoff_for(recorded_session):
            findings.append(
                f"{row['decision_id']}: label bar for {row['instrument_id']} was not available "
                f"until {label_bar.available_at}, after the outcome's own recorded_session "
                f"{recorded_session}'s cutoff"
            )
    return findings
