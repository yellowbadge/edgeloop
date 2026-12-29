# M5 Section 2: shadow engine implementation plan (synthetic-only)

**Status: proposal, not approved, not started.** Written after M5 Section 1 (M5-05 through M5-08)
was accepted by the founder for synthetic-data research only (D-16, 2026-12-26). Nothing in this
plan is implemented. Stop here for the founder's review and approval before writing any code.

## 1. Scope and non-negotiables (restated from the founder's instruction)

- Synthetic data only. No broker integration, no real market data, no remote push.
- No promotion and no activation. A shadow run is evidence to look at, never an action that
  changes which strategy is live. `approved_by` is never set by an assistant (unchanged from
  every earlier milestone).
- Only a **fresh, post-fix validated trial** is shadow-eligible: a trial whose `PASSED` verdict
  was produced (or re-verified) under this session's fixed pipeline — EL-037 (execution-gate
  revaluation), EL-039 (atomic window-reuse), EL-040 (Holm verification-before-ranking) all in
  effect. A `PASSED` verdict recorded *before* commit `6de00b8`'s fixes is not automatically
  eligible; see §3.
- **Immutable champion/challenger versions.** A shadow run is pinned, at creation, to the exact
  `champion_config_hash`/`challenger_config_hash` the trial was judged under — never re-derived
  from a live, possibly-since-edited `StrategyConfig` file. If either hash cannot be independently
  recomputed from stored inputs at shadow-run creation time, creation is refused.
- **Separate, risk-gated simulated portfolios.** Each shadow run is its own isolated paper-style
  portfolio, going through the real `risk.gate.check` the same way `PaperService` already does —
  never a risk-gate-free replay path (the same principle ADR-030 already established for the
  Validator's backtest).
- **Reproducible comparisons.** A shadow run's own content-addressed identity must let anyone
  independently reproduce it from its inputs, the same discipline `trader.orchestration.backtest`
  and `trader.orchestration.integrity.verify_reproducibility` already apply to a trial's backtest.
- **Auditable shadow-run history.** Append-only, like every other history table in this codebase
  (`experiment_events`, `holdout_windows`, `paper_steps`, `model_versions`).
- **Labelled clearly, everywhere it is shown.** A shadow run is historical simulation over
  already-known synthetic bars, never forward evidence, exactly as ADR-030/§9 of
  [SESSION_HANDOFF](SESSION_HANDOFF.md) already distinguish PAPER from HISTORICAL. The label is
  not cosmetic: nothing may compute a metric that treats a shadow run's returns as if they came
  from genuinely unseen future data.

## 2. What "shadow" means here, precisely

A shadow run replays a PASSED challenger (and, for comparison, its champion) forward over
synthetic sessions the trial's own evaluation window never used — sessions the trial's backtest
could not have seen, because they come after its `window_end` in the same dataset snapshot. This
is **not** a second backtest over already-scored history (that would be reusing evidence
`holdout_windows`/EL-039 already guards against) and **not** forward paper trading on real data
(M5 Section 2 is explicitly synthetic-only). It is the operational dry run this project needs
before a human would ever consider approving a promotion: does the challenger keep behaving
sensibly, under the real risk gate, over data it has never been scored against, run session by
session the way a live paper run actually advances.

## 3. Eligibility: which trials may start a shadow run

A trial may start a shadow run only if, at the moment of the request:
1. Its terminal verdict (`experiments.recorded_verdicts`) is `PASSED`.
2. Its registered `gates_hash` matches the currently-configured synthetic gates file (no judging
   a trial under one evaluation policy and shadowing it under a different one).
3. `integrity.verify_reproducibility` can be **re-run right now** against the trial's registered
   inputs and still reports `reproduced=True` with the same gate inputs that produced the
   `PASSED` verdict — i.e., shadow eligibility is re-verified at the moment of the request, never
   assumed from the stored verdict row alone. This directly extends EL-040's "verify before
   trusting a stored number" principle to the shadow boundary, and is how a pre-`6de00b8` `PASSED`
   verdict becomes eligible automatically once re-verified under the fixed pipeline, with no
   separate manual re-grading step.
4. There is no existing, non-abandoned shadow run already open for the same `challenger_config_hash`
   (one challenger, one active shadow run at a time — a second request resumes or reports the
   existing one rather than starting a concurrent duplicate).

A trial that fails any of these is refused with a specific reason, the same fail-closed posture
`verify_reproducibility` already uses.

## 4. Data model (proposed migration `0008`)

Two new append-only tables, modelled directly on `experiment_events`/`holdout_windows` and
`paper_steps`'s own patterns — no new storage engine, no new transaction model.

```
shadow_events                               shadow_steps
---------------------------------------     ---------------------------------------
id               INTEGER PK, autoincrement   id               INTEGER PK, autoincrement
shadow_run_id    TEXT (content-addressed)    shadow_run_id    TEXT
trial_id         TEXT   -> experiment_events champion_run_id  TEXT (own isolated paper run id)
event            TEXT   created|step|closed  challenger_run_id TEXT (own isolated paper run id)
champion_config_hash TEXT                    session          TEXT
challenger_config_hash TEXT                  champion_nav_paise   INTEGER
policy_hash      TEXT                        challenger_nav_paise INTEGER
gates_hash       TEXT                        risk_state       TEXT
dataset_snapshot_id TEXT                     at               TEXT ISO timestamp
window_start_session TEXT (first shadowed session, exclusive of the trial's own window)
detail_json      TEXT                        detail_json      TEXT
at               TEXT ISO timestamp
```

- `shadow_run_id` is a content hash of `(trial_id, champion_config_hash, challenger_config_hash,
  policy_hash, gates_hash, dataset_snapshot_id, window_start_session)` — the same
  content-addressing discipline `backtest.run_window`'s own `run_id` already uses, so two
  independent shadow-run creation attempts from the same trial under the same inputs collide on
  one id rather than creating two, and any later re-derivation can confirm nothing was edited.
- Both tables get the same append-only triggers every other history table already has
  (`CREATE TRIGGER ..._no_update/_no_delete`), following `migrations/0001_m1.py`'s existing
  `_APPEND_ONLY` pattern.
- A shadow run never writes to `paper_runs`/`paper_steps`/`ledger_entries` — it gets its own
  isolated champion and challenger paper runs (via the same `PaperService`/`Engine` machinery a
  trial's backtest already uses, each with its own fresh cash and ledger), identified by
  `champion_run_id`/`challenger_run_id` in `shadow_steps`, so a shadow run's figures can never be
  confused with, or accidentally merged into, the live paper run's own ledger or NAV.
- No new column anywhere pointing at "the active strategy" — there still is no such pointer in
  this codebase today (confirmed: no `is_active`/promotion table exists yet), and Section 2 does
  not introduce one; that belongs to M5-03 (approval binding and promotion), explicitly out of
  this plan's scope.

## 5. Module: `trader.shadow` (new, layer alongside `trader.experiments`)

- `start(connection, trial_id, *, champion, policy, gates, actor) -> str` (returns
  `shadow_run_id`): performs the §3 eligibility re-check, computes the content-addressed id,
  inserts the `created` `shadow_events` row. Refuses (does not insert) on any eligibility failure,
  with the specific reason as the exception's message — same fail-closed style as
  `integrity.verify_reproducibility`.
- `advance(connection, shadow_run_id, sessions: int, *, champion, policy) -> list[ShadowStepResult]`:
  advances both the champion's and the challenger's own isolated `PaperService` run by `sessions`
  held-back sessions (starting from `window_start_session`, strictly after the trial's own
  `window_end` — enforced, not trusted, by checking against the dataset's own session calendar the
  same way `verify_reproducibility` already does for a trial's window), going through the real
  risk gate for every order. Appends one `shadow_steps` row per advanced session, and a `step`
  `shadow_events` row summarizing the batch. Refuses to advance past the dataset snapshot's own
  last available session (no synthetic extrapolation).
- `close(connection, shadow_run_id, reason: str) -> None`: appends a `closed` `shadow_events` row.
  A closed shadow run can still be read; it can never be advanced again. Closing is purely
  record-keeping — it does not promote, approve, or activate anything.
- `read(connection, shadow_run_id) -> ShadowRun`: the read model a CLI/API/UI surface renders —
  every field of it must carry, or be rendered next to, the literal label **"SIMULATED SHADOW —
  historical replay of already-known synthetic data, not forward evidence"** (see §7).
- `verify(services, isolated, shadow_run_id) -> ShadowReproducibilityCheck`: an independent,
  isolated-database reproduction of a shadow run's own `shadow_steps`, mirroring
  `integrity.verify_reproducibility`'s own isolated-rerun-and-compare design exactly, so a shadow
  run's own history is just as independently checkable as a trial's backtest is.

`trader.shadow` imports `paper`, `orchestration.paper` (for `PaperService`) and `experiments` (to
read a trial's registered inputs and verdict), but — like `experiments`, `critic` and `researcher`
before it — **cannot import anything that would let it write risk limits, gate logic, or the
registry's `approved_by` field**. A new boundary test in `tests/security/test_boundaries.py`
enforces this the same way the existing four boundary tests do for `learning`/`registry`/
`experiments`/`critic`/`researcher`.

## 6. CLI/API surface (read/advance only, no activation control)

- `edgeloop research shadow-start <trial_id>` / `POST /api/v1/research/shadow` — starts a shadow
  run for an eligible `PASSED` trial.
- `edgeloop research shadow-advance <shadow_run_id> <sessions>` / a corresponding POST route —
  advances it.
- `edgeloop research shadow-status <shadow_run_id>` / `GET /api/v1/research/shadow/{id}` — read
  only, the §5 `read()` model.
- No route or command approves, activates, or sets `approved_by`. That is M5-03's explicit scope,
  not this one's.

## 7. UI: Research Lab extension, read-only

A new section inside the existing Research Lab tab (not a new tab, following the same scope
trade-off §6's M4 review already documented for UI-03/04/05): a shadow-run table for `PASSED`
trials, each row showing champion-vs-challenger NAV/drawdown/turnover over the shadowed sessions
so far, and the session count against D-10's proposed shadow minimum (13 weekly reviews, 30
matured decisions — still only a proposal, not approved; this plan does not resolve D-10, only
surfaces the count against it). Every row and every chart carries the same "SIMULATED SHADOW,
historical replay, not forward evidence" label from §5, rendered, not just linked — the same way
the existing frontend has no `post` call anywhere in the read-only Research Lab tab today. No
approve/activate control anywhere in this surface; that is M5-03/UI-06's scope.

## 8. Testing plan

- Unit: `trader.shadow`'s pure parts (content-addressed id computation, eligibility-refusal
  reasons, window-boundary enforcement) against a disposable database, following
  `test_risk_audit.py`'s and `test_experiments.py`'s own pattern of exercising storage/logic
  directly rather than only through the full pipeline.
- Integration: a real `PASSED` trial (reusing `_C_LUCKY_PASSING_FAMILY`-style calibrated fixtures
  or a fresh simple one) started as a shadow run, advanced several sessions, and independently
  reproduced via `verify()` — mirroring `test_learning_loop.py`'s and
  `test_integrity.py`'s existing real-pipeline style.
- Crash recovery: a hard kill mid-`advance()`, followed by a resumed `advance()` call, confirmed
  not to duplicate `shadow_steps` rows or double-advance a session — the same drill
  `test_learning_loop_crash_recovery.py` already ran for the learning loop itself (EL-023's
  precedent, and EL-032/033/036/038's races as the concurrency failure modes to actively probe
  for here too, not assume absent).
- Boundary: a new `tests/security/test_boundaries.py` case proving `trader.shadow` cannot import
  anything that reaches risk-limit mutation, the registry's `approved_by`, or order placement.
- A new demo-candidate scenario (`docs/EXPERIMENT_DESIGN.md` style): C-VOL's own "PASSED → shadow
  → eligible for approval" row, already flagged in §5 of
  [SESSION_HANDOFF](SESSION_HANDOFF.md) as M5's natural starting demonstration, run end to end
  through this module once built.

## 9. Explicitly out of scope for this plan

No promotion (M5-03), no activation, no rollback (M5-04), no approval-binding UI (UI-06), no real
market data, no broker integration, no remote push, and no change to `risk.gate.check`, any risk
limit, or the evaluation gates file. `approved_by` is never set by this module or by an assistant.

## 10. Open questions for the founder, before implementation starts

1. D-10 (shadow minimum: 13 weekly reviews, 30 matured decisions) is still only a proposal. Should
   this plan build the minimum-check now (informational only, gating nothing) or defer it to M5-03?
2. Should a shadow run be allowed to span more than one dataset ingest (a later, revised
   snapshot), or must it stay pinned to the one `dataset_snapshot_id` it started under? This plan
   assumes the latter (pinned), matching `holdout_windows`' own non-drift discipline.
3. Retention: does a closed shadow run's history stay forever (append-only, like everything else
   here), or does the founder want an explicit archival/export path for it separately?

---
Written after D-16 (M5 Section 1 acceptance for synthetic-data research). Nothing above is
implemented. Awaiting the founder's approval before any code for M5 Section 2 is written.
