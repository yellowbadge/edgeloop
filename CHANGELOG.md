# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); [Semantic Versioning](https://semver.org/).

## [Unreleased] — 0.1.0
### UI-06 and RP-2: research terminal redesign, Approval Centre, Settings, 2026-12-29
Visual/UX overhaul of the frontend plus the previously-missing Approval Centre (UI-06). Built on
`001125a`; no engine, risk, validation or promotion code was touched. M5-02/03/04 remain not
accepted -- this pass changes nothing about that.
#### Added
- `frontend/src/views/ApprovalCentre.tsx` (UI-06): read-only active-champion status, an on-demand
  independently re-derived eligibility/reproducibility check against a closed shadow run, the full
  append-only promotion history, and a table of the exact CLI commands for the three human-only
  mutating acts (`promotion approve`/`rollback`/`activate`). No button here can approve, roll back
  or activate anything.
- `frontend/src/views/Settings.tsx`: theme choice (persisted per-browser), dataset/rights-policy
  listing, and an explanation that there is no file upload/export or broker-connection control
  anywhere in this UI, by design.
- Three new, read-only backend routes in `src/trader/api/app.py`: `GET /api/v1/promotion/history`,
  `GET /api/v1/promotion/current`, `GET /api/v1/promotion/shadow/{shadow_run_id}/eligibility`. The
  last re-derives eligibility and reproducibility from scratch via the same `trader.shadow` calls
  `promotion.approve()` itself uses, and always tears down its own throwaway isolated-rerun
  database in a `finally` block. No mutating route exists for approve/rollback/activate anywhere in
  the API; `tests/integration/test_promotion_api.py` (23 tests) checks this across every HTTP verb.
- `frontend/src/styles.css` rewritten as a token-based design system: graphite palette, light/dark
  via `[data-theme]` and `prefers-color-scheme`, restrained teal/amber/red semantic accents,
  tabular numerals, and `prefers-reduced-motion` respected on every transition. Documented in
  `docs/DESIGN_SYSTEM.md` (rewritten to describe what was actually built).
- New shell in `frontend/src/App.tsx`: persistent sidebar nav (seven sections now, including
  Approval Centre and Settings), sticky topbar with the simulation-mode badge, active-run context
  and a theme toggle; collapses to a horizontal nav strip under ~56rem.
- New shared components in `frontend/src/common.tsx`: `Panel`, `StatGrid`/`Stat` (tone-aware metric
  tiles), a tone-aware `Badge`, and `useTheme`.
- A session/NAV chart on Command Centre, fed by the `history` field the paper-run `Portfolio`
  endpoint already returned (no new backend endpoint needed), shown once at least two historical
  sessions exist. Its point-to-path scaling math is left as a `TODO(human)` marker for a human to
  design; it is currently a stub returning an empty path, so the chart renders nothing yet rather
  than guessing at the intended scaling.
- A first-run onboarding panel on Command Centre, shown only when no dataset and no research run
  exist yet, with the CLI commands to generate a synthetic demo.
#### Changed
- Existing views (`MarketScout`, `PortfolioRisk`, `TradeJournal`, `ResearchLab`, `CommandCentre`)
  restyled onto the new `Panel`/`StatGrid`/`Badge` primitives; no change to data flow, API calls or
  component props beyond `CommandCentre`'s risk-status row moving into the persistent topbar (now
  shown in two places; `App.test.tsx` updated to expect both).
- `frontend/src/api.ts`: added `PromotionEvent`, `Champion`, `Eligibility` types; added the
  already-backend-returned `history` field to the `Portfolio` type and `rights_policy_id` to
  `Dataset` (both existed in the API response and were simply missing from the frontend type).
- `frontend/src/common.tsx`'s `useTheme` now fails safe around `localStorage`, since storage can be
  unavailable in real private-browsing contexts, not only in the test environment that surfaced it.
#### Verified
- `npm --prefix frontend test` (12/12) and `npm --prefix frontend run build` (tsc + vite), both
  clean. `uv run ruff check`/`uv run mypy src` clean (79 files). Targeted backend regressions:
  `test_promotion_api.py` (23) + `test_api_access.py` (14) + `test_boundaries.py` (reran) +
  `test_services_db_api.py` (reran) + `test_promotion.py` (17) = 91 passed.
- Real browser walkthrough (Playwright, 1440x900) covering every view, both themes, a responsive
  breakpoint, and keyboard focus. Screenshots in `docs/screenshots/ui06-rp1/`.
#### Not done this pass
- No new trial was run to reach a genuine PASSED verdict to screenshot the Approval Centre's
  eligible path -- per instruction, no further calibration search was run.
- The NAV chart's line-drawing math is an intentional `TODO(human)` stub, not an oversight.

### RP-1 engine integration pass: hardened approval, resolved-run binding, activation, 2026-12-28
Builds on (not replaces) the pass below; hardens `trader.promotion.approve()`/`rollback()` and adds a
separate, explicit activation step. No further calibration search run or required for the research
preview — this pass's own honest refusals are the demonstration, not a gap.
#### Changed
- `trader.promotion.approve()` no longer trusts a stored `"passed"` string: it now requires the shadow
  run closed and non-empty, independently re-derives eligibility via a real call to
  `shadow.check_eligibility()` against a fresh isolated rerun, and independently re-verifies via a real
  call to `shadow.verify()`. Atomically rejects a duplicate approval and, new this pass, a
  **stale-champion** approval (the shadow run's own recorded champion no longer matches the currently
  active one).
- `trader.promotion.rollback()`'s restored "prior" champion now always resolves to a real run, never
  `null` — including the very first promotion's own baseline.
#### Added
- Migration `0010`: four resolved-run columns on `promotion_events`
  (`new_resolved_run_id`/`new_resolved_shadow_run_id`/`prior_resolved_run_id`/
  `prior_resolved_shadow_run_id`), binding every promotion to the exact `paper_runs` row its hash came
  from.
- `trader.promotion.resolve_champion_strategy()`: re-derives a promotion's pinned strategy and its own
  hash from the actual resolved run, failing closed on any tamper/mismatch.
- `trader.promotion.activate_in_new_paper_run()`: a separate, explicit human action (never auto-run
  from `approve()`) that starts one new, purely additive synthetic paper run on the resolved champion
  strategy. Existing runs/ledgers/risk state are left untouched.
- `trader promotion activate` CLI command.
- `tests/integration/test_promotion.py` rewritten to 17 tests, including an honest, unmonkeypatched
  refusal of a real ineligible trial, and new activation/tamper-rejection coverage. A new test-only
  monkeypatching technique (modeled on `test_learning_loop.py`'s existing precedent) exercises
  `approve()`'s other mechanics without any bypass in production code.
#### Fixed (documentation)
- `docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md`: removed the RP-1 acceptance requirement for "one genuine
  synthetic demo trial reaching `PASSED`" — no further calibration search is in scope for the research
  preview; the honest rejection/inconclusive outcomes and blocked promotion are the demonstration.
- `docs/ENGINE_READINESS_MATRIX.md`: rewritten for the hardened design and this framing.
#### Cleanup
- Removed 357 leaked `edgeloop-isolated-rerun-*`/`edgeloop-shadow-verify-*` throwaway temp directories
  (771 MB) accumulated by `integrity.build_isolated_services`/`shadow.verify()` across this session's
  test runs — the likely mechanism behind an earlier `ENOSPC` disk-exhaustion incident this session.

### RP-1 engine completion: M5-03 approval/promotion and M5-04 rollback, 2026-12-28
CLI-only (never wired into `trader.api`); test-only mechanics, per instruction — M5-02 remains
unaccepted (no genuine `PASSED` witness exists anywhere in this codebase).
#### Added
- `trader.promotion`: `approve()` binds one explicit human approval (`reviewed_by` must start with
  `"human:"`) to a shadow run's own exact, re-verified hashes (champion/challenger config, policy,
  gates, dataset snapshot, `validation_manifest_hash`) — refuses a non-`PASSED` trial, a duplicate
  promotion, or evidence that no longer reproduces right now (`shadow.verify()`), with the specific
  reason. `rollback()` reverts the most recent, not-yet-rolled-back promotion to its own recorded
  prior champion as one new append-only event, never editing the row it reverses.
- `promotion_events` table (migration `0009`), append-only, one linear history; `new_champion_config_hash`
  of the latest row is the active champion hash — a read model only, never consulted by anything that
  actually runs a strategy (see the module's own docstring).
- `trader promotion approve|rollback|history|current` CLI commands.
- `tests/integration/test_promotion.py` (9 tests): real `approve()`/`rollback()` mechanics against a
  real, test-only-created shadow run, built the same documented way `test_shadow.py`'s own
  `_start_bypassing_eligibility` already does.
- `tests/security/test_boundaries.py`: `promotion` cannot reach `registry` or `risk.gate`, and `api`
  cannot import `promotion`.
#### Fixed (documentation)
- `docs/EXPERIMENT_DESIGN.md` §5 and `docs/IMPLEMENTATION_PLAN.md`'s "First demo" script both claimed
  C-VOL "passes"; its real verdict is `REJECTED` on `max_turnover_ratio` (EL-034) — a rejection
  control, not a passing candidate. Both now say so, matching the prior pass's own correction to
  `docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md`.
#### Added (docs)
- `docs/ENGINE_READINESS_MATRIX.md`: implemented/verified/blocked status for every M-numbered engine
  workflow, and the current ML research-only boundary.

### Data-readiness final correction: snapshot schema compatibility, 2026-12-28
Self-caught before this pass's own point-in-time ingestion guardrail (schema v1→v2) was ever committed.
#### Fixed
- `trader.data.snapshot.load_snapshot` verified content hashes by re-dumping records reconstructed
  through *today's* Pydantic models, which silently fills in new fields' defaults before hashing — so a
  genuine pre-existing v1 snapshot's recomputed hash would never match its stored one once the v2 fields
  existed. Content is now verified against the raw rows exactly as stored, before any in-memory upgrade to
  the current schema. Added an explicit rejection for an unrecognized `schema_version`.
#### Added (tests)
- `tests/unit/test_snapshot_schema_compat.py`: a hand-built, genuine v1-shaped snapshot (not a v2
  write/read round trip) loads with identity and content preserved; a tampered v1 bar is rejected; an
  unknown schema version is rejected. Confirmed meaningful by reverting the fix and observing 2 of 3 tests
  fail with the predicted error before reapplying it.
#### Documented, not changed
- `TimestampProvenance.SOURCE_DECLARED`'s docstring now states explicitly that this value means
  "unverified," not "trustworthy" — every provider shipped so far (including `SyntheticProvider`/
  `FileProvider`) defaults to it, and a real, licensed provider should declare `ANNOUNCED`/`DERIVED` with
  real evidence rather than relying on it to skip the question.

### M5 Section 2 (M5-02): isolated shadow portfolios, synthetic-only, 2026-12-26
Built against the final safety commit `17931e4` (M5 Section 1), per the founder's own amendments to
`docs/M5_SECTION_2_PLAN.md`. Adds a shadow-run engine that replays a PASSED trial's exact champion/challenger
configs through the real, risk-gated paper path in an isolated per-run database, under CLI control only. No
promotion, activation, approval binding or rollback (M5-03/M5-04); no real market data; nothing pushed.
#### Added
- `trader.shadow`: starts, advances and closes an isolated shadow portfolio pair (champion vs. challenger)
  for a trial that cleared the full corrected validation pipeline (independent replay, leakage, risk, Holm
  correction, holdout). Each shadow run gets its own dedicated SQLite database under
  `<data_dir>/shadow/<shadow_run_id>/`, built once via `trader.orchestration.integrity.build_isolated_services`
  and reused for the life of that run — never the shared live-paper ledger, never a mutable strategy
  reference. Pins the complete strategy/policy/config manifests, dataset snapshot, costs, seed, and
  code/environment hashes at start; the shadow run id is itself content-addressed off the trial id and
  pinned snapshot, so the same trial can never silently start two divergent shadow runs. Held-back sessions
  are enforced strictly after the evaluation window; synthetic-only inputs are enforced at every entry
  point (dataset snapshot rights check repeats inside `shadow.start`, not just at trial registration time).
- Migration `0008_shadow.py`: three append-only tables (`shadow_events`, `shadow_steps`, plus the shared
  `shadow_steps` per-run isolated store) with triggers that `RAISE(ABORT, 'append-only')` on any `UPDATE` or
  `DELETE`, matching the existing experiment-history pattern. Partial unique indexes
  (`uq_shadow_created`/`uq_shadow_closed`) make `created`/`closed` shadow_events naturally idempotent under
  concurrent calls — a losing concurrent `start`/`close` gets `IntegrityError`, caught and turned into the
  winner's own result, never a duplicate run or a crash.
- CLI (`edgeloop shadow start|advance|close|show`) is the only way to start, advance or close a shadow run —
  per the founder's explicit override of the plan's §6 POST routes, the Research Lab API's shadow endpoints
  are read-only (`GET` only; no mutating route exists). `advance` is idempotent by persisted request id:
  calling it twice with the same `--request-id` after a crash or a retry returns the same recorded result
  rather than re-advancing or erroring, and reconciles cleanly against a mid-step `SIGKILL` with no
  duplicate, skipped or extra session.
- Research Lab frontend: a read-only Shadows section listing shadow runs and their champion/challenger
  step-by-step divergence; D-10's weekly-review/matured-decision minimums (13/30) are displayed informationally
  against each run's progress, never gating anything, since D-10 remains provisional.
- `tests/integration/test_shadow.py` (8 tests): genuine PASS → shadow; refusal of a legacy trial (different
  `gates_hash`) and of a trial lacking a terminal PASSED verdict; snapshot/manifest mismatch refusal;
  isolation from the live paper ledger; synthetic-only boundary enforcement; reproducibility (a shadow run's
  own isolated replay must match); concurrent `start` (5 threads, exactly one shadow run created); concurrent
  `advance` (no duplicate steps); a hard `SIGKILL` mid-`advance`, confirmed to resume with no duplicate,
  skipped or extra session via the real installed `edgeloop` binary. `tests/security/test_boundaries.py`
  gained `test_shadow_cannot_reach_registry_approval_or_the_risk_gate_directly`.
#### Fixed
- **EL-044, found and fixed:** `shadow.advance`'s own request-id idempotency pre-check read the `step` event
  from the outer, live database (where `created`/`closed` already live), but the actual `step` event insert
  wrote into the shadow run's own isolated database — a different SQLite file. A retry with the same
  `request_id` could never find its own prior step and always re-ran the whole advance, failing closed with
  a spurious `Conflict` from the isolated database's own unique index instead of returning the cached
  result. Fixed by moving the `step` shadow_events insert to the outer database, matching where
  `created`/`closed` are written and read.
#### Documented, not a defect
- **EL-043 (informational):** `evaluate_generation`'s Holm family-size floor
  (`family_size = max(MAX_TRIALS_PER_GENERATION, len(rows)) = max(20, 1)`) means even a single-trial
  generation must clear a one-sided bootstrap p-value of `alpha/20 = 0.0025`. A bounded search (documented in
  full in [C_SHADOW_CALIBRATION](docs/C_SHADOW_CALIBRATION.md)) found no genuinely distinct, real
  single-trial synthetic backtest anywhere near that bar (best found ≈0.0296–0.0383, roughly an order of
  magnitude short; longer windows made the measured edge worse, not better — consistent with noise, not a
  persistent effect). Per the founder's own instruction's contingency clause, this is reported as the
  blocker it is, not worked around: the acceptance test fixture pins the real pipeline's own verdict on this
  scenario as `INCONCLUSIVE`/`multiplicity_correction`, and every shadow-mechanics test instead uses a
  second, genuinely different, non-overlapping-window trial verdicted directly via
  `experiments.record_verdict`, bypassing only the Holm step — never a relaxed gate, never a fabricated PASS.
  This is the deliberate, already-accepted (M4-06/M5 Section 1) anti-p-hacking floor working as intended,
  not a bug, and must not be weakened.

### M5-02 corrective pass (not yet accepted), 2026-12-27
The founder rejected the M5-02 acceptance report above and ordered a focused corrective pass, not a
redesign, preserving the 327-test baseline. No gate relaxation, real data, promotion, M5-03, activation,
rollback, push or commit — stopped for review per the founder's own instruction.
#### Fixed
- **EL-045, found and fixed:** `shadow.verify()` counted `shadow_steps` against the outer `services`
  database, which always read zero rows (the table was only ever written to the per-shadow-run isolated
  database both arms shared), so `verify()` returned `reproduced=True` trivially on every call — it was never
  actually replaying anything. `shadow_steps` now lives in the outer database for real, written atomically
  with the `step` shadow_events row.
- **EL-046, found and fixed (three compounding gaps):** (1) `check_eligibility` trusted a stored `"passed"`
  event at face value — a manually-inserted, legacy, or tampered verdict passed every check that only
  re-verifies the backtest, never the verdict itself. Now independently re-derives the verdict from the
  isolated rerun's own verified metrics (recomputing `Metrics`, re-running `evaluate_gates`, re-checking the
  raw bootstrap p-value against the single-trial Holm floor) before trusting it. (2) `advance()` passed an
  absolute session count as `PaperService.advance`'s relative `sessions` argument, so two calls of 5 could
  land anywhere except 10. Now persists an immutable `target` event (new `shadow_events` type) before touching
  either arm, then advances each arm only by its own remaining distance to that target. (3) Champion and
  challenger shared one database/risk ratchet within a shadow run, so a planted halt in one arm could leak
  into the other's risk state. Each arm now gets its own dedicated, persistent database
  (`shadow/<run_id>/champion/`, `.../challenger/`); `shadow_steps`/`shadow_events` moved to the outer database
  as a cross-arm summary.
#### Changed
- `tests/integration/test_shadow.py`: the old `_c_shadow_fixture`'s manually-inserted-PASS workaround is
  retired — it is exactly the "direct-PASS workaround" the founder's instruction ordered removed, and the
  strengthened `check_eligibility` now correctly refuses it (confirmed by
  `test_a_manually_inserted_pass_is_refused`, using that old bypass as the regression case). Replaced by a
  deterministic, explicitly planted C-MECHANISM fixture (see `docs/C_SHADOW_CALIBRATION.md`); shadow-mechanics
  tests use a test-only `_start_bypassing_eligibility` helper that mirrors `start()`'s own internal creation
  steps, skipping only the eligibility check.
- Research Lab UI and CLI `shadow status`: each arm's own weekly-review and matured-decision counts, max
  drawdown and turnover ratio are now shown separately from the session count (previously the session count
  alone was compared directly against D-10's weekly-review/decision thresholds, conflating units) and
  comparatively (champion vs. challenger side by side). No action controls were added — the Research Lab
  shadow routes remain `GET`-only.
#### Documented, not a defect
- **EL-047 (informational):** the deterministic planted-mechanism search for point 2's positive control found
  a genuine Pareto frontier, not a single clean winner — configurations clearing the Holm floor top out around
  1.2-1.4% excess return, short of the gates' 2.0% materiality floor; configurations reaching 2%+ need enough
  magnitude concentration that their bootstrap variance fails the Holm floor instead. Root cause: the
  strategy's own `trend_100>0` trend-following eligibility filter structurally excludes a sustained-decline
  instrument after ~70-150 sessions, and the gates' own ~1-year minimum window limits how long a drag can run.
  The frozen fixture clears Holm (`p=0.0019`) and fails only materiality (`min_point_estimate_pct`) — reported
  as the mechanism test it is, per the founder's own instruction, never as alpha evidence.

### M5-02 outstanding items 1–3 addressed (not yet accepted), 2026-12-27
Preserved behind local checkpoint commit `9fef6ed` (the six-point pass above, explicitly labelled not
accepted). This entry covers a further pass addressing the three items the founder separately called
outstanding. No gate relaxation, real data, promotion, M5-03, activation, rollback, push, or commit beyond
the checkpoint.
#### Fixed
- **Item 1 (cross-process serialization):** `shadow.advance()`, `shadow.close()`, and `start()`'s own
  creation section are now wrapped in `shadow._shadow_run_lock`, an `fcntl.flock` (exclusive, blocking) on a
  per-shadow-run lock file under `<data_dir>/shadow_locks/`. `flock` serializes by open file description, so
  it blocks concurrent callers identically whether they are different threads or different `edgeloop`
  processes. Confirmed with genuine concurrency, not simulated: 5 threads issuing the same `request_id`
  against a 10-session advance land on exactly 10 sessions, not 50; 4 threads with distinct request ids each
  requesting 5 sessions land on exactly 20; a `close()` fired while a 60-session `advance()` is in flight on
  another thread always resolves to one of two all-or-nothing outcomes (0 steps with the advance raising
  `ShadowClosed`, or 60 steps with no error) — never a torn, partial state.
- **Item 1 (continued):** `shadow.verify()` treated an empty `shadow_steps` summary as unconditionally
  `reproduced=True`. It now checks both arms' own `paper_steps` tables whenever the summary is empty, and
  fails closed — naming the arm and session count — if either arm shows real progress the summary never
  recorded, closing a crash-shape gap between an arm advancing and the later write of the cross-arm summary.
- **Item 2 (sealed-family eligibility provenance):** `check_eligibility` previously re-verified a trial's
  *backtest* but still trusted that its stored verdict came from a genuine sealed-family Holm judgment. It
  now requires `experiments.is_sealed(generation_id)`, requires the trial's own `holdout_windows` row (proof
  it went through `experiments.record_verdict`, not a bypass), requires `data_kind == SYNTHETIC` and the
  `synthetic-test-v2` risk policy, and re-derives the single-trial Holm floor from the trial's actual sealed
  family size (`max(MAX_TRIALS_PER_GENERATION, experiments.trial_count(generation_id))`) rather than a fixed
  floor of 20 — closing a soundness gap where a real family larger than 20 has a stricter true floor than the
  fixed one. Regression-tested with a verdict whose re-derived p-value (~1e-4) clears even the old fixed
  floor by a wide margin but is still correctly refused because its generation was never sealed, and with a
  sealed generation whose verdict event was inserted directly (bypassing `record_verdict`, so no
  `holdout_windows` row exists).
#### Documented, not a defect
- **EL-048 (informational):** the new positive-control fixture required by item 3
  (`StrategyConfig(target_weight=0.08)`, champion `max_names=3` vs. challenger `max_names=10` over 10
  synthetic instruments all given non-negative drift forever, so none ever falls out of the `trend_100>0`
  eligibility filter) produces a large, genuinely significant effect (`raw_p_value≈9.999e-05`, far inside the
  Holm floor) but is rejected on `max_turnover_ratio` (measured `turnover_ratio≈2.324` against the gate's cap
  of `1.0`) — a different bottleneck than C-MECHANISM's materiality/significance tension (EL-047). Root
  cause: holding 10 names instead of 3 at the same flat per-name weight roughly triples capital turned over
  per rebalance, independent of the extra names' profitability. Run once through the real lifecycle, no
  sweep, no threshold change; reported as the measured bottleneck per the founder's own fallback instruction.
  See `docs/C_SHADOW_CALIBRATION.md`.

### Founder follow-up on item 3: C-SELECTION, a genuine stock-selection fixture (not yet accepted), 2026-12-28
Further pass on top of the section above, still behind checkpoint `9fef6ed`. The founder asked for a
*separately frozen* positive-control fixture that plants a stock-**selection** advantage rather than
EL-048's capital-**deployment** one: champion and challenger hold the same number of positions at the same
`target_weight=0.08`, differing by exactly one allowed `StrategyConfig` field (`max_vol`). No gate
relaxation, real data, promotion, M5-03, activation, rollback, push, or commit beyond the checkpoint. The
real lifecycle was run once; the result is `REJECTED`, reported as instructed, with no further parameter
adjustment attempted afterward.
#### Fixed
- The shared `_record()` test helper (`tests/integration/test_shadow.py`) hard-coded a `field="max_names"`
  hypothesis for every `experiments.register(...)` call, regardless of which field the caller's
  champion/challenger pair actually differed by — harmless for C-MECHANISM and C-POSITIVE-CONTROL (both
  differ by `max_names`), but it caused `evaluate_generation`'s integrity check to correctly refuse this new
  fixture (`failed_gates=['reproduction']`) before any economic result was computed, since the stored
  hypothesis did not reproduce the real challenger. Added an optional `hypothesis` parameter, default `None`
  (every existing caller's behavior is unchanged); a caller whose fixture differs by another allowed field
  now supplies its own matching hypothesis. Test-harness correctness fix only — no frozen fixture's data,
  thresholds, or historical result changed. All 27 tests in `tests/integration/test_shadow.py` pass together
  after this change, including both pre-existing positive-control fixtures.
#### Documented, not a defect
- **C-SELECTION (informational):** holding the number of positions and the per-name weight equal between
  champion and challenger does not equalize risk. Champion (`max_names=7, max_vol=0.20`) holds 7
  zero-volatility names; challenger (same config, `max_vol=0.25`) holds the same count but swaps in 3
  persistently higher-momentum, higher-volatility names for 3 of the weakest ones. Real, measured result:
  `REJECTED`, `failed_gates=['max_drawdown_worsening_pp', 'max_turnover_ratio']` — both guardrails fail
  together. `raw_p_value=0.0033` also does not clear the single-trial Holm floor (`0.0025`) here, unlike
  C-POSITIVE-CONTROL's overwhelming significance. The volatility *character* of the selected names,
  independent of added capital or headcount, is what the real pipeline rejects on. Run once through the real
  lifecycle, no sweep, no threshold change. See `docs/C_SHADOW_CALIBRATION.md`.
- **C-POSITIVE-CONTROL relabeled, content unchanged:** now documented explicitly as a *turnover-rejection
  control* (its edge is capital-deployment, not selection), for contrast with C-SELECTION above. No
  threshold, result, or verdict changed.

### Conclusion of the M5-02 synthetic calibration exercise, 2026-12-28
Three frozen synthetic fixtures (C-MECHANISM, C-POSITIVE-CONTROL, C-SELECTION) have now been run through
the real lifecycle; every real verdict reached is `INCONCLUSIVE` or `REJECTED`, never `PASSED`. **M5-02 is
implemented but acceptance is blocked by the absence of an authentic, validated PASS-to-shadow witness** —
a real trial that earns a genuine `PASSED` verdict and is then genuinely shadow-started, advanced, closed,
and verified through the real, unbypassed `shadow.start()`. That has not happened; the `start → advance →
close → verify` legs continue to rely solely on the separate, explicitly test-only bypass-eligibility
trial. This pass's own verification (27 tests, `tests/integration/test_shadow.py` alone) is kept distinct
from the earlier, separate full-suite run (344 tests, §"outstanding items 1–3 addressed", 2026-12-27) — the
full suite was not re-run after this pass's own changes, since no lifecycle reached `PASSED`. See
`docs/SESSION_HANDOFF.md` §13h and `docs/M5_03_READINESS.md` (a read-only planning document, not yet
implemented) for the next-stage readiness review. No gate relaxation, real data, promotion, activation, or
push; changes committed locally as a new checkpoint carrying forward the "NOT ACCEPTED" labelling.

### EL-031: independent feature-level provenance, bounded to rule-based decisions, 2026-12-28
Founder-authorized, synthetic-only follow-on built against checkpoint `9b840cb`, after the M5-02
synthetic calibration exercise concluded (see the section above). Closes EL-031, the previously-open
limitation that `integrity.scan_leakage`/`scan_label_maturity` never reconstructed which specific bar a
*feature* computation actually read — only ever a decision's own current-session bar. No threshold,
strategy, risk limit, or existing verdict changed; M5-02's own acceptance status is unaffected (still no
authentic PASSED witness) and is not claimed to be.

#### Added
- `trader.orchestration.integrity.scan_feature_provenance`: independently re-derives `mom_126_5`,
  `trend_100`, `vol_60` and each session's `regime_on` index directly from a dataset snapshot's own bars
  and corporate actions — a from-scratch point-in-time gate, a separately-coded back-adjustment, and
  separately-coded window/momentum/volatility math, never calling `features.build.compute` or
  `data.universe.MarketIndex`, and never re-running the production pipeline and comparing outputs (a
  same-code "replay" would reproduce a bug baked into shared code identically every time; only a
  separate re-derivation from the raw inputs can catch one). Scans every decision for a run, including
  excluded (`BLOCKED`) candidates. `_el031_values_match` is the numeric-comparison rule: both sides
  `None` match; one side `None` and the other a real number never match (CLAUDE.md invariant 3 — missing
  is a distinct state, not "close to zero"); a non-finite present value never matches anything; two
  present values match under `math.isclose(rel_tol=1e-10, abs_tol=1e-12)`.
- Folded into the existing `leakage_findings` count at both call sites
  (`learning_loop.evaluate_generation`, `shadow.check_eligibility`), exactly as `scan_label_maturity` was
  folded in alongside `scan_leakage` for EL-030 — no new gate, no new threshold.
- `tests/unit/test_feature_provenance.py` (14 tests): a clean control agreeing with the real
  `features.build.compute` on a genuine drifting price path; a late-available lookback bar inside the
  100-session window; a true data gap in the same window; a wrong 125- vs 126-session calendar offset in
  momentum; a 2-for-1 split announced after the decision's own cutoff; directly tampered `detail_json`
  evidence with no data defect at all; a `BLOCKED`/excluded candidate's tampered values still caught; a
  `regime_on` mismatch against the independently-recomputed eligible cohort. Two of these also assert the
  pre-existing `scan_leakage` finds nothing on the identical row, demonstrating the gap closed rather
  than only asserting it. 6 further unit tests cover `_el031_values_match` directly (both missing, one
  missing, near-zero, harmless rounding, material difference, non-finite).

#### Measured, not a defect
- Performance overhead: on the real C-MECHANISM fixture's challenger run (10 instruments, 500 decision
  rows), `scan_feature_provenance` averaged ~126 ms/call versus ~3.4 ms/call for the pre-existing
  `scan_leakage` + `scan_label_maturity` combined (20-iteration average against one real backtest's rows).
  Runs once per not-yet-judged trial, bounded by `MAX_TRIALS_PER_GENERATION`, not in a per-decision loop.

#### Verification record for this pass
`tests/unit/test_feature_provenance.py` (14 tests) and `tests/unit/test_integrity.py` (6 tests, unaffected)
pass; `ruff check` and `uv run mypy src` clean. `tests/integration/test_shadow.py`'s full 27 tests —
exercising the real `evaluate_generation`/`shadow.check_eligibility` paths with this change wired in —
were run twice: the first run showed one failure in
`test_concurrent_start_calls_for_the_same_trial_produce_exactly_one_shadow_run` (`failed_gates=['reproduction']`,
a gate this change does not touch); the second full run passed all 27, and the same single test passed 5/5
run in isolation — treated as a pre-existing, order/load-dependent flake surfaced under full-suite
contention, not a regression from this change. The wider project test suite was not re-run this pass
(out of scope for this bounded task).

#### Explicitly not done this pass
No M5-03 promotion/approval binding, no rollback, no new fixture calibration, no threshold change, no
real-data download, no commit, no push. `docs/M5_03_READINESS.md` §1 updated to reflect this as
implemented (for rule-based decisions only); every other section of that document remains an unauthorized
plan, unchanged.

### EL-031 corrective pass: three review findings, 2026-12-28
Founder-authorized corrective pass on top of the 360-test EL-031 checkpoint above, addressing exactly
three review findings. No strategy, risk limit, or evaluation threshold changed; no historical verdict
changed; M5-02 remains unaccepted.

#### Fixed
- **Finding 1 (dividend adjustment):** `_el031_adjusted_close`'s dividend branch picked the latest *raw*
  bar before `ex_date` as the cum-dividend reference close, regardless of whether that bar was itself
  cutoff-visible. Now requires `_el031_visible_close` on the candidate session too, falling back further
  if the nearest one is late; contributes no factor at all if no visible reference exists.
- **Finding 2 (integrity before Holm):** `learning_loop.evaluate_generation` ran the leakage/feature-
  provenance scan *after* Holm's family-wide step-down already used each trial's p-value. Moved the scan
  into the verification pass, before the p-value decision: a trial that reproduces but is leaky now gets
  the same conservative `p=1.0` a failed reproduction gets (still counted toward `family_size`), cached and
  reused verbatim when gates are evaluated afterward.
- **Finding 3 (coverage):** both call sites only ever scanned the challenger run's base arm, never the
  champion arm or either stressed rerun, and the regime cohort/per-row eligibility check trusted each
  decision's own stored `BLOCKED`/`reason_code` label. `ReproducibilityCheck` now also exposes
  `champion_run_id`/`champion_stress_run_id`/`challenger_stress_run_id`; both call sites scan all four
  (deduplicated, cached). Added `_el031_universe_members`/`_el031_reason_not_eligible`, independently
  reconstructing membership and eligibility from the dataset's own raw inputs rather than the stored label;
  disagreements are now their own finding. A wholly absent `detail_json` key is now reported distinctly
  from one present but explicitly `null`.

#### Added (tests)
- `tests/unit/test_feature_provenance.py`: 7 new tests (late-arriving dividend reference, no-history
  dividend reference, independently-eligible-but-stored-BLOCKED, reason_code mismatch,
  should-have-been-excluded-but-wasn't, missing-key-vs-explicit-null, champion-only defect invisible to a
  challenger-only scan) — 21 tests in the file total, all passing.
- `tests/integration/test_learning_loop.py::test_a_leaky_but_reproducing_trial_is_forced_conservative_and_cannot_help_another_trial`:
  two real, independently-run trials, both genuinely reproducing; `scan_leakage` monkeypatched to flag one
  trial's own run id. Confirms it is forced to `p=1.0`, cannot be Holm-significant, and cannot tighten its
  honest sibling's rank/threshold — 8 tests in the file total, all passing.

#### Measured, not a defect
- Performance overhead: `scan_feature_provenance`'s expanded scope measured at ~3.2 ms/call
  (20-iteration average) against a synthetic scratch fixture (20 instruments, 300 sessions, one decision
  row per instrument) — a different fixture size from the first pass's ~126 ms/call figure, so not directly
  comparable; re-measure against a real fixture before relying on either number for capacity planning.

#### Verification record for this pass
`tests/unit/test_feature_provenance.py` (21 tests) and `tests/unit/test_integrity.py` (6 tests,
unaffected) pass; `tests/integration/test_learning_loop.py` (8 tests, including the new regression) pass;
`ruff check` and `uv run mypy src` clean on every changed file. `tests/integration/test_shadow.py` rerun to
confirm the Finding 3 call-site change there did not regress it: 26/27 passing, plus the same
pre-existing, order-dependent `test_concurrent_start_calls_for_the_same_trial_produce_exactly_one_shadow_run`
flake already documented above (`failed_gates=['reproduction']`, a gate this pass's code never touches),
reconfirmed passing 3/3 in isolation. The full suite was **not** rerun this pass, per instruction.

#### Explicitly not done this pass
No M5-03 promotion/approval binding, no rollback, no new fixture calibration, no threshold change, no real
data, no commit, no push.

### EL-031 final bounded correction, 2026-12-28
Founder-authorized final bounded correction on top of the corrective pass above, fixing a bug in that
pass's own Finding 3, adding a cohort-completeness check, and expanding leakage/label-maturity scanning
to all four run arms. No strategy, risk limit, or evaluation threshold changed; no historical verdict
changed; M5-02 remains unaccepted.

#### Fixed
- **EXIT/NOT_IN_UNIVERSE vs. BLOCKED conflation:** the corrective pass's own membership/eligibility check
  treated any independently-found exclusion reason on a current member as requiring `BLOCKED`. But
  `signals.baseline.decide` only emits `BLOCKED` for a current member that failed eligibility; a held
  instrument that dropped out of the universe entirely is correctly `EXIT`/`NOT_IN_UNIVERSE`, never
  `BLOCKED` — these are mutually exclusive by the production code's own branch order. The prior check would
  have wrongly flagged every ordinary `EXIT`/`NOT_IN_UNIVERSE` row. `scan_feature_provenance` now
  distinguishes the two cases, each with its own reason-code check.
- **Cohort completeness:** no check existed for a universe member or held position silently missing its
  own decision row entirely. Added a per-session comparison of `members | held_instruments` (held
  positions independently reconstructed from `paper_valuations.holdings_json`, a non-`decide()`-derived
  artifact) against the actual decision rows present. A wholly-missing `paper_valuations` row is itself
  reported as missing required evidence, never silently treated as "nothing held."
- **Coverage gap carried over from Finding 3:** `scan_leakage`/`scan_label_maturity` (unlike
  `scan_feature_provenance`) were still only ever called on the challenger run's base arm. Both call sites
  now scan all four deduplicated run ids (`integrity_scan_cache`, renamed from `feature_provenance_cache`).

#### Added (tests)
- `tests/unit/test_feature_provenance.py`: renamed and rewrote the prior pass's now-incorrect
  "should-have-been-excluded" test into `test_catches_a_nonmember_incorrectly_treated_as_eligible`
  (negative) and added `test_a_held_position_that_dropped_out_of_the_universe_is_correctly_not_flagged`
  (positive — the exact case the prior pass's code would have wrongly flagged);
  `test_catches_a_member_silently_missing_its_own_decision_row`; `test_catches_a_missing_paper_valuations_row`.
  24 tests in the file total, all passing, alongside `tests/unit/test_integrity.py`'s unaffected 6.

#### Corrected (2026-12-28): the "unresolved shadow flake" entry above was a misattribution
- A bounded log-evidence investigation found that `failed_gates=['reproduction']` — the symptom the entry
  above attributed to `test_concurrent_start_calls_for_the_same_trial_produce_exactly_one_shadow_run` —
  does not occur against that test in any retained log. It traces to an unrelated test
  (`test_demo_candidates.py::test_c_lucky_holm_correction_...`, a different `challenger_run_id mismatch`,
  from a different, unrelated-failures-laden full-suite run two days earlier). The one retained log where
  the concurrent-start test itself failed shows a different, already-fixed symptom: a `TypeError` in that
  test's own now-refactored concurrency harness, which cannot recur against the current implementation. No
  log shows the current test ever failing with `failed_gates=['reproduction']`, or with anything else. The
  leaked-temp-directory theory remains a real, independently-confirmed code smell worth fixing on its own
  merits, but was never tied to an observed failure — see BUGS.md for the full evidence trail.

#### Verification record for this pass
`tests/unit/test_feature_provenance.py` (24 tests) and `tests/unit/test_integrity.py` (6 tests,
unaffected, 30 total) pass; `tests/integration/test_learning_loop.py` (8/8, 550s) and
`tests/integration/test_shadow.py` (27/27, 333s) pass — confirming the four-arm scan expansion introduced
no false positive against real generations/shadow runs. `ruff check` and `uv run mypy src` (76 source
files) clean on every changed file. The full suite was **not** rerun this pass, per instruction.

#### Explicitly not done this pass
No accounts, tokens, market-data downloads, payments, broker access, risk changes, promotion, or push.
M5-02 remains unaccepted.

### M5 Section 1: final safety patch, accepted for synthetic-data research 2026-12-26
Bounded follow-on to M5-07 (previous entry below): three findings against exact commit `6de00b8`,
no risk-limit change, no acceptance-threshold change, no shadow engine, no real market data, no
push. **Accepted by the founder for synthetic-data research only** (D-16); the shadow engine
(M5 Section 2) is separately gated and has not started.
#### Fixed
- **EL-037, fixed** (previously documented and deliberately left unfixed by M5-07 as
  `risk.gate.check`'s own limitation): `paper.engine.Engine._settle`/`_fill` priced every fill's
  own sector/gross/cash/position check off a `marks` dict rebuilt as `previous.marks | {iid:
  price}` -- so a same-session sibling bought *earlier* in the same `_settle` call stayed priced
  at *yesterday's* close for every later fill's own check, even though the real ledger already
  held it at today's price. Fixed by threading one running, per-session `marks: dict[str, int]`
  through every fill this session (seeded from `previous.marks`, updated with each fill's own
  executed price immediately after it settles), so a later-settling fill's own check sees every
  earlier-settling sibling's true price, while a not-yet-settled sibling (later in the
  sell-before-buy, then priority/instrument-id sort order) stays correctly invisible -- no
  lookahead. `trader.orchestration.risk_audit`'s own replay basis was updated identically so its
  audit still mirrors the now-fixed gate. New regression:
  `tests/integration/test_paper.py::test_a_same_session_gap_cannot_hide_a_sector_breach_from_a_later_sibling_buy`
  (three same-sector instruments, one gapped; confirmed to fail pre-fix at ~25.64% true sector
  exposure and pass post-fix at ~25.00%, via a deliberate `git stash` A/B against the pre-fix
  engine).
- Holm's family p-values are now computed only after each not-yet-judged trial's own independent
  replay verification, using the registered seed and the *verified* return series
  (`check.isolated.challenger_base`/`champion_base`), never the unverified `running[trial_id]`
  stored blob `evaluate_generation` previously read straight from before any verification ran. An
  invalid, missing, or non-reproducing trial now gets the single most conservative p-value, 1.0 --
  it still counts toward `family_size` (Holm's correction is no weaker for anyone else because of
  it), but can never itself be declared significant and, because ties break by `(p_value,
  trial_id)` and 1.0 always sorts last, can never displace a genuine trial into an earlier, looser
  rank either. An already-judged trial's p-value is read back from its own immutable, previously-
  verified verdict record, never recomputed from the untrusted `running` blob a second time. New
  tampered-family regression:
  `tests/integration/test_learning_loop.py::test_a_tampered_trial_in_a_family_is_forced_conservative_and_cannot_help_another_trial`
  (a second, forged `running` event with fabricated daily returns is appended for one real trial
  after its real backtest; confirmed the forgery is caught by `verify_reproducibility`'s per-arm
  comparison, forced to p=1.0, and a genuine sibling trial's own rank/threshold is completely
  unaffected -- confirmed to fail pre-fix, via the same `git stash` A/B technique, with the forged
  trial's p-value coming through as `9.999e-05` instead of `1.0`). The two frozen C-LUCKY fixtures
  (`docs/C_LUCKY_CALIBRATION.md`'s original and passing-candidate families) are unmodified and
  still pass.
- **EL-039, found and fixed:** `experiments.window_reused` was checked in its own, separate
  read-only transaction, *before* the later transaction that called `record_verdict` (which
  inserts the `holdout_windows` row) -- two different, concurrently-evaluating generations over an
  overlapping window could each see "not yet reused" and each successfully claim the same
  evidence. Fixed by moving the re-check *inside* `record_verdict` itself, atomically, serialized
  by the same write-lock-bump idiom `experiments.register` already uses for its own
  check-then-insert: whichever generation's `record_verdict` call commits first makes its
  `holdout_windows` row visible to every later caller's own re-check, so at most one generation's
  trial can ever claim a given (lineage, overlapping-window) pair. `record_verdict` now returns the
  `(verdict, failed_gates)` it actually persisted, since it may itself downgrade a caller's
  pre-computed verdict to `INCONCLUSIVE`/`window_reused`. New deterministic regression:
  `tests/unit/test_experiments.py::test_two_different_generations_racing_record_verdict_over_the_same_window_split_cleanly`
  races `record_verdict` directly (bypassing the full backtest pipeline) across 10 independent
  generation pairs sharing lineage/champion/window; confirmed to pass 5/5 runs post-fix and fail
  3/3 runs pre-fix, via the same `git stash` A/B technique. A first, full-pipeline regression
  (`tests/integration/test_learning_loop_crash_recovery.py::test_two_different_generations_racing_over_the_same_window_at_most_one_claims_it`)
  was also added and kept as a realistic end-to-end exercise of the real call path, but its own
  docstring now records that it does not reliably discriminate pre/post-fix under GIL contention
  with real backtest work, and defers to the unit test above as the authoritative proof.
#### Known limitations (documented, not fixed this pass; no risk limit or verdict changed)
- **EL-040 (new, Low):** mid-session, a traded instrument's `marks` entry reflects its own real
  executed price the moment it fills, but an *untraded* instrument's entry stays at the previous
  session's close until `_value()` runs its own universe-wide revaluation at session end -- by
  design (the running `marks` dict EL-037's fix introduced only ever updates on an actual fill),
  not a defect: the session's authoritative, final NAV is always `_value()`'s own end-of-session
  figure, never an intra-session gate snapshot. Worth knowing before reading risk-gate telemetry
  mid-session.
- **EL-041 (new, Low):** EL-039's write-lock serialization guarantees at most one generation can
  *claim* an overlapping window, but does not avoid wasted compute: both generations' full
  backtests still run to completion before the race is resolved at verdict-recording time, so the
  loser's entire backtest cost is spent before its trials are downgraded. Correctness is
  preserved; efficiency is not optimized. Would need a check earlier in the pipeline (at
  registration or run time, not only at verdict time) to avoid, which is out of this bounded
  pass's scope.
- EL-031 remains open (feature-level provenance is still not independently re-verified per trial),
  unchanged by this pass, and stays a separate pre-ML-promotion review item.
- Scope held: no shadow engine, promotion, approval or activation work; no real market data
  accessed; nothing pushed; `approved_by` never set by the assistant; risk limits, acceptance
  thresholds and every existing verdict unchanged.

### M5 (in progress): M5-05/M5-06 adversarial validation and crash recovery, 2026-12-24
#### Added
- `tests/integration/test_demo_candidates.py`: C-LEAK, C-CLONE, C-VOL and C-LUCKY now each
  demonstrated end to end through the real pipeline (`backtest.run_window`,
  `evaluate_generation`, real decision/order/fill/ledger rows via content-addressed `run_id`s),
  not hand-built `ArmResult`s. C-LEAK plants a corrected `available_at` on one real bar and shows
  `scan_leakage` catches it, with a clean control on the unmodified dataset. C-CLONE shows an
  identical challenger collides on `run_id` with the champion (zero excess return). C-VOL shows a
  challenger with attractive returns but `turnover_ratio` above the guardrail. C-LUCKY runs a
  frozen 20-trial family (seed 200, `start_index=880`, 260 sessions; see
  `docs/C_LUCKY_CALIBRATION.md`) with clean provenance on every trial, confirms at least one
  nominally significant p-value (< 0.05) is blocked by Holm correction, and cross-checks the
  project's `holm_rejections` against an independently written Holm implementation.
- `trader.orchestration.integrity`: `verify_reproducibility` now returns a `ReproducibilityCheck`
  with explicit `reasons`, and additionally (a) rejects an incomplete registration manifest before
  anything else, (b) recomputes `experiments.window_fingerprint` and compares it to what was
  stored, closing a gap where train/tune/test separation could be tampered with independently of
  the window dates it is supposed to derive from, and (c) compares the recomputed
  `challenger_run_id` to what was stored, catching silent input drift. New
  `scan_label_maturity` independently recomputes each matured decision's label-horizon bar and
  checks it was truly available at or before that decision's own cutoff, auditing label integrity
  as a second surface alongside feature-availability leakage.
- `src/trader/db/migrations/versions/0005_experiment_dedup.py`: a partial unique index on
  `experiment_events(generation_id, challenger_config_hash) WHERE event='registered'`, closing a
  genuine registration race (EL-032) found by a concurrent-threads test:
  `experiments.register`'s insert is now wrapped to turn the database's own constraint violation
  into `DuplicateHypothesis`, rather than relying solely on the earlier read-then-write check.
- `trader.experiments.recorded_verdicts` and `evaluate_generation`'s use of it: a second call to
  `evaluate_generation` over an already-judged generation now returns the stored verdicts directly
  instead of re-calling `record_verdict`, which previously double-appended both the
  `experiment_events` row and the `holdout_windows` row for every trial (EL-033).
- `tests/integration/test_learning_loop_crash_recovery.py`: real subprocess kill tests against the
  installed `edgeloop` CLI (hard kill mid-generation, resume with no duplicate trials; one worker's
  hard kill never touches a concurrent generation's rows) plus the registration-race and
  duplicate-evaluate-idempotency tests above.
#### Fixed
- `src/trader/cli/main.py` has no `if __name__ == "__main__"` guard, so `python -m
  trader.cli.main` silently does nothing; crash-recovery subprocess tests now invoke the real
  installed console script instead.
### M5 Section 1 closeout: EL-034 fixed, EL-035 found and fixed, C-LUCKY reconciled, 2026-12-25
#### Fixed
- **EL-034** (previously reported above as an outstanding limitation): `backtest.run_window`'s
  `risk_violations` count now comes from `trader.orchestration.risk_audit
  .detect_unauthorized_execution`, counting only genuinely unauthorized, risk-increasing
  executions, not passive `POSITION_DRIFT`/`SECTOR_DRIFT` drift events the champion alone
  generates by holding positions over time. This was already implemented before this pass; what
  this pass fixed was `tests/integration/test_demo_candidates.py`'s own assertions, still written
  against the old pre-fix behaviour (`REJECTED`/`risk_violations` for every trial), which masked
  the fact the real pipeline now reaches guardrails/improvement correctly. `test_c_clone_...` now
  asserts `INCONCLUSIVE`/`min_point_estimate_pct` or `materiality_margin_pct` (zero excess return,
  real identical-`run_id` collision); `test_c_vol_...` now asserts `REJECTED`/`max_turnover_ratio`
  specifically. The "two-layer real-vs-isolated comparison" these tests used as a workaround is
  kept only as a cross-check — the two now agree.
- **EL-035** (new, found and fixed this pass): `trader.orchestration.integrity`'s
  `_IGNORED_COLUMNS` omitted `risk_seq` (`paper_valuations` only) — a pointer into the database's
  own global `risk_events.seq` autoincrement, not a business output, that legitimately differs
  between an original run's database and an isolated rerun's fresh database (different histories
  of other runs' risk events ahead of each). This made `verify_reproducibility` fail closed with a
  false "paper_valuations differs" finding for any run checked against a database with a different
  risk-event history, even when every actual decision, holding and valuation was byte-identical —
  confirmed via a standalone repro isolating `risk_seq` as the only differing field (e.g.
  `645 vs 0`, `916 vs 271`, all other fields equal). Fixed by adding `risk_seq` to
  `_IGNORED_COLUMNS`, matching `paper_views`'s own `skip` set.
- `src/trader/orchestration/backtest.py`'s `_register_and_run` test helper (in
  `tests/integration/test_demo_candidates.py`) hardcoded `source_revision=""` instead of calling
  `trader.orchestration.services.source_revision()`, producing a spurious "missing
  source_revision" integrity reason on every trial; and the same helper omitted
  `champion_stress_run_id`/`challenger_stress_run_id` from the metrics dict passed to
  `experiments.record_running`.
#### Added
- `_C_LUCKY_PASSING_FAMILY` (`tests/integration/test_demo_candidates.py`): a second, separately
  calibrated frozen 20-trial family (seed 200, `start_index=580`, 260 sessions; full exploration
  history in `docs/C_LUCKY_CALIBRATION.md`'s "Attempt 6") in which two real challengers
  (`target_weight=0.14`/`0.16`) independently clear every non-multiplicity gate and would pass at
  nominal significance (p=0.0214/0.0229), but are denied specifically by Holm's step-down
  correction over the full family — proven through the real `evaluate_generation` pipeline, not an
  isolated statistical function. The original locked family (`_C_LUCKY_FAMILY`,
  `start_index=880`) is preserved unchanged as its own regression test: its two nominal hits
  (p=0.0296, p=0.0415) independently fail `min_point_estimate_pct` materiality, which is a real,
  documented property of that calibration, not a bug.
- `test_c_lucky_holm_correction_blocks_an_otherwise_passing_candidate`
  (`tests/integration/test_demo_candidates.py`): new test using `_C_LUCKY_PASSING_FAMILY`, asserts
  both winning trials show `holm_rejected is False`, `failed_gates == ["multiplicity_correction"]`,
  and a raw p-value matching an independently computed Holm cross-check.
- `tests/integration/test_learning_loop.py`'s own C-LUCKY test (`run_generation`'s per-trial
  registration path, not `test_demo_candidates.py`'s helper) reconciled onto
  `_C_LUCKY_PASSING_FAMILY` at the same window, after confirming this module's own independently
  calibrated 20-variant family (seed 11) never produces a nominal hit at all.
#### Known limitations (unchanged from above, still open)
- EL-031: `scan_leakage`/`scan_label_maturity` do not trace which specific feature-computation
  step read a given bar; a leak introduced purely inside `features/build.py`'s own logic would not
  be caught. EL-005/EL-006 (charges unverified against a real contract note); D-04/D-05 (no real
  data source or universe approved); D-08's real gates file still not activated; `approved_by`
  still never set by an assistant.

### M5-07: Section 1 hardening pass, independent review of `0a1a3ca`, 2026-12-26
#### Added
- `trader.orchestration.risk_audit.detect_unauthorized_execution` rewritten from the 1.5x
  end-of-session heuristic to an exact, per-fill reconstruction of the same live basis
  `risk.gate.check` itself used: each session's own fills are replayed in their actual settlement
  order (`_fills_by_session` preserves `order_events`' own insertion order, matching
  `paper.engine._settle`'s sell-before-buy ordering), reconstructing the exact `book.holdings` and
  cash the real gate saw at the moment of *each* buy fill's own check -- never a single
  before/after snapshot for the whole session. Two false-positive bases were found and fixed en
  route to this design, both via real backtest runs, not by inspection alone: comparing against
  the session's *own final* marks/NAV (an earlier attempt) flagged ordinary same-session price
  drift in untraded names as a breach; and basing the sector/gross baseline on each session's
  *start-of-day* holdings (a second attempt) still counted an instrument sold *earlier* the same
  session at its stale, pre-sale size, crediting none of the room its sale had freed up, and
  wrongly flagged the buy that legitimately used it (confirmed on `test_c_vol_`'s `hold_rank=1`
  scenario). The final design's own narrow, by-design blind spot -- a same-session sibling buy
  that settles *later* is correctly invisible to an earlier buy's own check, exactly as it is to
  the real gate, so two individually-correct buys in the same sector/bucket can still leave the
  session's *true* combined exposure a hair over cap -- is `risk.gate.check`'s own limitation, not
  this audit's, documented as EL-037 and deliberately not flagged. Five finding classes:
  `UNAUTHORIZED_POSITION_BREACH`, `UNAUTHORIZED_SECTOR_BREACH` (new -- the audit previously had no
  sector coverage at all), `UNAUTHORIZED_GROSS_BREACH`, `UNAUTHORIZED_CASH_FLOOR_BREACH`, and
  `UNAUTHORIZED_BUY_WHILE_RESTRICTED` (a buy filled while the account's *entering* risk state --
  the state its own fills were actually gated under -- was not RUNNING). `backtest.run_window` now
  audits all four arms (base *and* stress cost, for both champion and challenger -- an earlier
  pass only audited the two base-cost run ids) and supplies the dataset's own instrument-to-sector
  map. `tests/unit/test_risk_audit.py` (12 cases, built directly against a disposable database
  since the real paper engine's own gate structurally prevents every one of these breaches from
  occurring naturally): each breach flagged exactly at the policy boundary (one share past the
  cap, not before), each matched by a passive-drift control with no fill that is *not* flagged,
  the entering-state sequencing checked both ways (a fill under a session's own newly-decided
  restriction is not flagged; a fill under the *previous* session's restriction is), and a
  dedicated regression test for the same-session sell-before-buy fix. Re-verified end to end
  against the real pipeline afterward: C-CLONE, C-VOL and C-LUCKY's Holm-correction family (plus
  `tests/integration/test_learning_loop.py`'s own C-LUCKY test) all reach their intended verdicts
  with zero spurious `risk_violations`.
- `trader.validation.gates.gates_hash` and two new `experiment_events` columns (`seed`,
  `gates_hash`; migration `0007`): a trial's registration is now bound to the exact evaluation-
  config values and seed it was promised to be judged against, before any result exists -- the
  same reasoning already applied to `champion_config_hash`/`policy_hash`/`window_fingerprint`.
  `verify_reproducibility` now takes a `gates` parameter, requires `seed`/`gates_hash` in the
  manifest (missing either fails closed), and rejects a mismatch against either.
- `trader.orchestration.integrity.ReproducibilityCheck` gained `isolated` (the `WindowResult` from
  the isolated, independent rerun) and `window_sessions` (independently derived from the
  registered window dates against the dataset's own calendar). `evaluate_generation` now derives
  every gate input -- all four arms' `ArmResult`s, `risk_violations`, `matured_decisions`,
  `oos_years` -- from this isolated replay exclusively, never from the stored, potentially-tampered
  `metrics_json`, except when `verify_reproducibility` failed closed before running any backtest at
  all (a malformed hypothesis), in which case `reproduced=False` already forces REJECTED regardless
  of which numbers feed the rest of `compute()`.
- `verify_reproducibility`'s same-database tamper check (comparing the live, content-addressed
  `result` against `stored_metrics`) now covers all four arms (previously only
  `champion_base`/`challenger_base`), rejects a non-finite value in any arm's daily returns, and
  additionally compares `risk_violations` and `matured_decisions`, not only daily-return series.
- `evaluate_generation`'s `record_verdict` call is now wrapped to catch `Conflict` (EL-036, found
  this pass): two evaluators racing on the same ungraded generation could both pass the sequential
  "already judged" check before either committed and both attempt `record_verdict`; the loser
  previously had the resulting `Conflict` propagate out of the entire call instead of resolving to
  the winner's persisted verdict. Fixed by re-reading the winner's verdict via
  `experiments.recorded_verdicts()` on conflict. New genuinely-concurrent test (two real `Thread`s
  calling `evaluate_generation` on the same generation at the same time, distinct from the
  pre-existing sequential duplicate-call tests, which never actually race):
  `tests/integration/test_learning_loop_crash_recovery
  ::test_two_threads_racing_to_evaluate_the_same_generation_return_the_one_persisted_result`.
- `critic.persist` now catches `IntegrityError` per insert (EL-038, found this pass): its
  existing-findings check was the same check-then-insert race EL-032 already fixed for
  `experiments.register`, never given the same fix -- a finding's id is a content hash, so two
  different generations started over the *same* `paper_run_id`/`as_of` derive identical finding
  ids and can both pass the check before either commits. Found live, not by inspection: M5 Section
  1's own new Finding-3 kill/retry acceptance test (two real generations sharing one paper run, one
  killed) crashed the *survivor* CLI process with exactly this `UNIQUE constraint failed:
  critic_findings.id`. No migration needed -- `critic_findings.id` is already a primary key, and
  findings are immutable/content-addressed, so the losing insert would have written a
  byte-identical row anyway. Re-verified: `tests/integration/test_learning_loop_crash_recovery.py`
  passes three runs in a row after the fix (it was deterministic, not flaky, before it).
- Reviewed "atomic evaluation" (sealing, interrupted-registration resume, reuse across lineage
  aliases and dataset-snapshot revisions) and found it already satisfied by pre-existing code
  (`generation_seals`/`is_sealed`/`seal()`, `find_registered`/`has_running`, `window_reused`'s
  `champion_config_hash`-based matching, which never keys on `dataset_snapshot_id`) -- added tests
  for the previously-untested-but-already-working cases rather than rewriting working code:
  `tests/unit/test_experiments.py::test_reuse_is_caught_under_a_different_lineage_alias_sharing_the_same_champion`,
  `::test_reuse_is_caught_across_a_revised_dataset_snapshot_of_the_same_dates`.
#### Known limitations (unchanged)
- EL-031 remains open and unaddressed by this pass (feature-level provenance, not re-verified per
  trial); this pass also corrected an inaccurate claim in `trader.orchestration.integrity`'s own
  module docstring that a `tests/unit/test_features_leakage.py` had already closed it -- that file
  does not exist. The structural mitigation it described (every bar `features.build.compute` reads
  goes through `MarketIndex.visible_bar`'s cutoff gate) is real, confirmed by direct reading of
  `features/build.py`, but is not independently re-verified by a dedicated test the way EL-030's
  resolution added for the bar-availability case. Learned-model promotion, the shadow engine and
  real market data remain out of scope for this pass, unchanged.

### M5 (in progress): EL-030 closeout, 2026-12-23
#### Added
- `trader.orchestration.integrity`: real per-trial reproducibility and leakage checks for the
  Validator (EL-030). `verify_reproducibility` rebuilds a trial's champion/challenger
  `StrategyConfig` from its stored hypothesis and the live champion, confirms the rebuilt configs
  hash to exactly the trial's registered hashes, re-runs `backtest.run_window` from those immutable
  inputs, and sets `reproduced=True` only if the recomputed daily-return series matches what was
  stored at registration, bit for bit. `scan_leakage` independently re-derives, from the dataset
  snapshot's own bars rather than trusting `trader.data.universe`'s own cutoff filtering, whether
  any decision in the re-run used a bar not yet available at its own session's cutoff.
- `evaluate_generation` now takes `champion`, `policy` and `actor` and calls both checks per trial
  instead of passing `reproduced=True`/`leakage_findings=0` by architecture assumption; the CLI's
  `research generation-evaluate` now also takes `paper_run` so it can resolve the same champion.
#### Known limitations
- `scan_leakage` checks the bar for a decision's own (instrument, session) against that session's
  cutoff; it does not reconstruct which specific bar a feature computation read, so it would not
  catch a leak introduced inside `features/build.py` itself (EL-031).
- `docs/EXPERIMENT_DESIGN.md`'s C-LEAK/C-CLONE/C-VOL demo candidates are still only exercised with
  hand-built `ArmResult` data (`tests/unit/test_validation_metrics.py`), not planted end-to-end
  synthetic scenarios; C-LUCKY is exercised end to end (`tests/integration/test_learning_loop.py`).
- Shadow testing, the promotion state machine, controlled activation, rollback and the Research Lab
  approval UI (M5 sections 2-6) are not yet built.

### M4: self-improving research and validation loop, 2026-12-23
#### Added
- `trader.critic`: deterministic trade review producing structured findings (forecast error,
  entry/exit quality, drawdown concentration, missed opportunities, unjustified no-trades) from a
  paper run as of a cutoff date, each with a sample count and an explicit uncertainty note. Never
  claims correlation proves causation; findings with no drawable pattern say so.
- `trader.researcher`: bounded hypothesis generator over an allowlist of `StrategyConfig` fields
  (`max_names`, `hold_rank`, `target_weight`, `max_vol`). Builds candidates via
  `StrategyConfig.model_validate`, so a proposal outside the field's declared bounds raises
  `BoundsExceeded` rather than being silently clamped (EL-027). Cannot alter risk policy or activate
  a strategy -- enforced structurally by `tests/security/test_boundaries.py`.
- `trader.experiments`: the holdout/experiment registry moved up from the M5 plan into M4 per
  founder instruction, ahead of allowing repeated experiments. Per-generation trial budget (20) and
  challenger-hash deduplication at registration; `holdout_windows` tracks consumption per lineage
  and generation, so a later generation re-scoring an already-judged window is downgraded to
  INCONCLUSIVE regardless of its own statistics, while several trials sharing one window *within*
  the same generation (exactly what Holm's correction is for) is not wrongly flagged (EL-029).
- `trader.orchestration.backtest` / `trader.orchestration.learning_loop`: the two-phase loop --
  `run_generation` reviews the champion, proposes candidates, computes the evaluation window from
  the dataset calendar, and backtests champion vs. challenger (base and +15bps stress cost) through
  the real risk-gated paper engine, never the risk-gate-free replay path; `evaluate_generation`
  then computes each trial's p-value, applies Holm's step-down over the whole registered family
  (`HOLM_ALPHA / (family_size - rank)`), and only then judges each trial against
  `trader.validation.gates` (reused unmodified) at its own Holm-adjusted confidence.
- `configs/experiments/evaluation_gates.synthetic.yaml`: the provisional D-08 gates as a
  synthetic-only test fixture (3yr/150-decision minimums relaxed to 1yr/20 for test speed;
  2pp drawdown/1.00 turnover/non-negative stress/95% one-sided/Holm up to 20 trials/0% materiality/
  2% minimum point estimate all as specified). `approved_by` is never set; a synthetic PASS does not
  authorize promotion.
- CLI: `edgeloop research generation-run` / `generation-evaluate`. API:
  `GET /api/v1/research/{findings,generations,experiments}` (pure reads, same session-token and
  Origin model as the existing routes).
- Frontend: a fifth, read-only Research Lab tab (model versions, Critic findings, per-generation
  trial tables, and a champion-vs-challenger scorecard against the registered gate profile). No
  Promote/Activate control exists anywhere in it.
#### Fixed
- EL-027: `Hypothesis.candidate()` used `model_copy(update=...)`, which pydantic v2 does not
  re-validate, letting an out-of-bounds field value through silently. Now `model_validate`.
- EL-028: a backtest window's matured-decision count was the session count, not the number of
  distinct weekly decision dates.
- EL-029: holdout-reuse checking lacked a `generation_id`, so the second trial sharing a window
  within one generation was wrongly flagged as reusing it.
#### Known limitations
- EL-030: `reproduced` and `leakage_findings` are not independently re-verified per trial (see
  BUGS.md) -- leakage is prevented by construction and reproducibility by the existing system-wide
  determinism check, but neither runs a dedicated per-trial re-execution/re-scan in M4.
- The demo-candidate suite in docs/EXPERIMENT_DESIGN.md (C-LEAK/C-CLONE/C-LUCKY/C-VOL) is exercised
  through the Validator verdict with hand-built `ArmResult` data (C-LEAK/C-CLONE/C-VOL) and a real
  20-trial generation (C-LUCKY); it does not yet use an actual planted-crash synthetic dataset end
  to end -- that, and the shadow/approval step, are M5 scope.

### Pre-M3 maintenance, 2026-12-23
#### Added
- D-09 resolved for synthetic simulation: `configs/risk/synthetic-test-v2.yaml` and the paired
  `configs/strategies/momentum-trend-v2.yaml`, separating a strategy's intended allocation target
  (8%, informational) from the gate's hard position cap (10%, unchanged, still enforced only by the
  gate). `RiskPolicy` gained an optional `target_position_pct` field (ADR-022). v1 of both files is
  kept unchanged for reproducibility. `edgeloop paper create` takes `--strategy` / `--policy` to use
  either pair; both default to v1.
- EL-024 fixed: `edgeloop paper strategy-set` / `strategy-rollback`, and
  `POST /api/v1/paper/runs/{id}/strategy` (+ `/rollback`), exposing the existing service methods.
#### Fixed
- EL-023: a hard process kill no longer leaves a run's job status stuck on `running`; the next
  `advance()` closes it out as `interrupted` first.
#### Changed
- CONTRIBUTING.md and docs/TEST_PLAN.md corrected: the licence section no longer says "pending" (it is
  prepared, pending ownership confirmation), and the requirements-to-tests matrix names real test
  files instead of paths that were never created.
- `approved_by` in `synthetic-test-v2.yaml` is intentionally left blank: a `synthetic_only` policy
  does not require it to be usable, and only the founder sets that field, by hand, per CLAUDE.md.

### Pre-M3 remaining items, 2026-12-23
#### Fixed
- EL-016: `features/build.py::compute()` now aligns every lookback (5/20/60/100/126-session) to the
  actual trading-session calendar instead of counting observations, so a name with a gap is never
  silently compared over a different, shifted set of dates. A gap inside a window now blanks that
  window (`NaN`/empty tuple) rather than quietly shortening it.
- EL-025: price-driven concentration breaches (position, sector, gross, cash floor) are now logged
  every session they persist, independently of account-wide loss/drawdown state. Per the founder's
  instruction: a further buy into an already-breached name/sector/gross bucket still clips to zero
  (`risk/gate.py::check()`'s existing clamp, unchanged), a sell is never blocked by these caps
  (unchanged), and account-wide halts are never triggered by a single name's or sector's drift.
#### Verified
- EL-023: a hard process kill's reconciliation is scoped to its own run's `job_events`; a new test
  confirms it never reconciles, or even reads, another run's active job.
- EL-024: `set_strategy`/`rollback_strategy` write only the run's strategy config; the run's
  `RiskPolicy` (synthetic-only flag, every cap) lives in immutable config captured at `create_run`
  and is structurally unreachable from that path, confirmed with a hostile strategy swap that still
  gets clipped to the original 10% cap.

### M2: paper trading (synthetic only), accepted 2026-12-23
#### Added
- Independent risk gate, account-wide risk states, synthetic test policy and an unapproved paper proposal.
- Stepwise paper engine with order lifecycle, decision journal, outcome labels, crash-safe persistence.
- Session-protected API, paper CLI commands, four-view terminal.
- Average-cost P&L, evaluation protocol (provisional), charge fixtures, CI workflow, Apache-2.0 licence files.
#### Fixed
- EL-009 to EL-015 (M1 review), and a migration race between processes.
#### Changed
- Fill size uses prior sessions' volume. STT rounds the trade value first. Imported data is not simulated.

### M1
### Added
- M1 foundation: typed models, SQLite migration, seeded synthetic data, hashed snapshots, rights and lineage, validation, point-in-time features, fixed baseline, research replay with corporate actions and dated charges, CLI, read-only API and page.
- Gate evaluator, power simulation and an unapproved gate proposal.
- EdgeCore reuse matrix and regression tests for its defects.
### Changed
- Repository moved outside iCloud-synced folders.
### Removed
- NSE MCP adapter from v1 scope.

## M0 (2026-12-23)
- Specifications, backlog, inherited-defect log and decision record.
