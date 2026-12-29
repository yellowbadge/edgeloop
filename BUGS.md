# Bugs

## Inherited from EdgeCore (`1d42206`, unmodified)
Reproduced with a stand-in `polars`, then **cross-checked on 2026-12-23** in a clone with its locked dependencies: its suite gave 167 passed and all four still reproduced, so its tests do not cover them.

| ID | Sev | Observed in EdgeCore | EdgeLoop status | Regression test |
|---|---|---|---|---|
| BUG-001 | High | Bootstrap lower bound differs between identical calls (−0.00055, −0.00065, −0.00062); benchmark passes no seed | Fixed: seed is mandatory | `test_bug_001_*` |
| BUG-002 | High | ₹1,00,000 buy charged ₹90, sell ₹180: STT on sells only, 3 bps exchange fee, slippage as a fee | Fixed: ₹118.74 buy, ₹103.74 sell; rounding rule unverified | `test_bug_002_*` |
| BUG-003 | Critical (P0) | 2:1 split drops NAV ₹99,955 → ₹74,955 | Fixed: 100 @ ₹100 → 200 @ ₹50, ₹10,000 unchanged, also through the replay loop | `test_bug_003_*`, `test_replay_actions.py` |
| BUG-004 | High | Rotation targeting 850 X / 100 Y ends at 149 X / 99 Y | Fixed: sells execute first | `test_bug_004_*` |
| BUG-005 | Medium | `paper/run_loop.py` values a held name with no cutoff close at zero (source inspection only, not executed) | Avoided: replay carries the last mark and flags it stale | `test_stale_mark_*` |

### Exact reproduction (EdgeCore)
```
git clone ~/Documents/Projects/EdgeCore /tmp/edgecore-check && cd /tmp/edgecore-check
uv sync --frozen --python 3.12
PYTHONPATH=src uv run --no-sync pytest -q
```
- 001: call `reports.bootstrap.paired_block_bootstrap` three times on the same series without `seed`; compare `ci_lower`.
- 002: `fee_paise(DEFAULT_COST_PROFILES[0], "buy" | "sell", 10_000_000)` returns 9000 and 18000.
- 003: `run_backtest` with cash 100_000_00 and policy `{"X": 0.5}`, raw price halving on 2024-01-09; compare `net_nav` 8 and 9 January.
- 004: `run_backtest`, flat price 100, policy `{"X":0.1,"Y":0.85}` on 2024-01-05 then `{"X":0.85,"Y":0.1}`; read final positions.
- 005: read the `else 0.0` branch in `paper/run_loop.py::propose_decision`.

## Found and fixed in EdgeLoop during M1
| ID | Defect | Found by |
|---|---|---|
| EL-001 | Uncomputable features stored as `NaN` (invalid JSON; signals API would fail) | test failure |
| EL-002 | Synthetic generator crashed at its own stated minimum sessions and instruments | tests |
| EL-003 | A blocked ingest wrote two audit events | code review |
| EL-004 | Stale mark on an ex-dividend date would count the dividend twice | code review |

## Found by the independent M1 review (fixed)
| ID | Defect | Test in `test_review_findings.py` |
|---|---|---|
| EL-009 | Same-day dividend and split restated a stale mark in input order, changing NAV | same-day combinations |
| EL-010 | Cash in lieu ignored the other same-day actions; pending sells could leave a residual share | same-day combinations |
| EL-011 | Fill size used the execution session's full volume | `test_fill_size_ignores_*` |
| EL-012 | A delisted name with leftover bars could be bought again | `test_nothing_trades_after_a_delisting` |
| EL-013 | Sizing NAV was wrong for a late split with no bar; valuation used late bars without flagging them stale | truncation test; replay now sizes from visible closes only |
| EL-014 | A second intent for the same name and side was reported filled but not booked | `test_a_repeated_intent_*` |
| EL-015 | Cash in lieu booked as realised profit with no cost released | `test_cash_in_lieu_*` |

## Found by the independent M2 review (fixed)
| ID | Sev | Defect |
|---|---|---|
| EL-018 | High | A manual halt, reset and resume restarted the drawdown peak, so the drawdown halt could be avoided |
| EL-019 | Medium | Sells accepted before a halt or review still filled without confirmation |
| EL-020 | Medium | A decision did not record which strategy configuration made it |
| EL-021 | Low | The fill-time cap recheck valued the existing holding at the previous close |
| EL-022 | Low | The API coerced request types; the schema was served without a session |

## Found and fixed pre-M3 (housekeeping, 2026-12-23)
| ID | Sev | Defect | Fix | Regression test |
|---|---|---|---|---|
| EL-023 | Low | A hard process kill leaves the latest job marked `running` forever; the step data itself was always consistent | `advance()` now closes out an orphaned `running` row as `interrupted`, with the progress it actually reached, before starting the next job. Reconciliation reads/writes `job_events` filtered by its own `run_id`, so a kill on one run can never touch another run's active job | `test_a_hard_kill_leaves_running_but_the_next_advance_closes_it_out`, `test_a_hard_kill_on_one_run_never_touches_another_active_runs_job` |
| EL-024 | Low | Strategy change and rollback existed only as a bare service call; no CLI or API command | Added `edgeloop paper strategy-set` / `strategy-rollback`, and `POST /api/v1/paper/runs/{id}/strategy` (+ `/rollback`). `set_strategy`/`rollback_strategy` write only `config_events.strategy_json`; the run's `RiskPolicy` lives in the immutable `config_json` captured at `create_run` and nothing in this path touches it, so a strategy swap (even a hostile one) cannot change `synthetic_only`, the policy id, or any cap | `test_strategy_set_and_rollback_from_the_cli`, `test_strategy_change_and_rollback_via_api`, `test_strategy_switching_cannot_change_the_risk_policy_or_bypass_its_caps` |
| EL-025 | Low | A sector, position, gross or cash-floor breach caused by price drift alone (no new order) was not journalled as its own event | `Engine._concentration_breaches()` logs POSITION_DRIFT/SECTOR_DRIFT/GROSS_DRIFT/CASH_FLOOR_DRIFT every session a cap stays breached, via a no-op escalation (`target == state.risk`) so account-wide loss/drawdown halts stay independent, per the founder's 2026-12-23 instruction. `risk/gate.py::check()` already clamps `room` to `max(..., 0)`, so a further buy into an already-breached bucket clips to zero without new code, and the sell branch never consults these caps at all, so a reduction is never blocked | `tests/unit/test_engine_concentration.py` (7 cases: each breach type, no escalation at RUNNING and at HALTED, non-positive NAV is skipped) |
| EL-016 | Low | Feature lookbacks counted observations, not sessions, so a name with gaps was compared over different dates than intended | `features/build.py::compute()` now aligns every lookback (`at`, `closes_window`, `daily_returns`, `traded_window`) to the actual session calendar, keeping `None`/`NaN` for any session the window can't fill, rather than silently shifting | `tests/unit/test_features.py` (4 cases: flat baseline, a gap outside the recent window, a gap inside it, `history` counts every visible bar) |

## Found and fixed during M4 (2026-12-23)
| ID | Sev | Defect | Fix | Regression test |
|---|---|---|---|---|
| EL-027 | High | `Hypothesis.candidate()`/`researcher._try()` built a modified `StrategyConfig` with `champion.model_copy(update={field: new_value})`, which pydantic v2 does not re-validate -- an out-of-declared-bounds value (e.g. `target_weight=-0.499`) passed through silently instead of raising `BoundsExceeded` | Switched to `StrategyConfig.model_validate({**champion.model_dump(), field: new_value})`, which validates every field including the changed one | `tests/unit/test_researcher.py::test_a_step_that_would_leave_the_declared_bounds_is_refused_not_clamped` |
| EL-028 | Medium | `backtest.WindowResult`'s matured-decision count was `len(daily_returns)` (one per session), not the number of distinct weekly decision dates -- a window's evidence would be overcounted roughly 5x | Added `backtest._matured_decisions()`, a real query over `decisions` joined to `decision_outcomes` counting distinct session dates, threaded through `learning_loop.run_generation`/`evaluate_generation` | covered by `tests/integration/test_learning_loop.py` (window sizing drives the evidence-gate assertions there) |
| EL-029 | Medium | The holdout-reuse check flagged a trial as reusing a window that a sibling trial in the *same* generation had only just registered -- Holm's correction depends on several trials sharing one window within a generation, so this would have wrongly downgraded every trial after the first to INCONCLUSIVE | Added a `generation_id` column to `holdout_windows` and an `exclude_generation` parameter to `experiments.window_reused()`, so only windows consumed by a *different* generation count as reused | `tests/unit/test_experiments.py::test_a_window_is_not_reused_within_its_own_generation`, `tests/integration/test_learning_loop.py::test_a_later_generation_against_the_same_window_is_downgraded_regardless_of_its_statistics` |

## Found and fixed during M5 (2026-12-23)
| ID | Sev | Defect | Fix | Regression test |
|---|---|---|---|---|
| EL-030 | Medium | `evaluate_generation` always passed `reproduced=True` and `leakage_findings=0` into `Metrics` on the strength of the pipeline's own architecture, never independently re-checked per trial | Added `trader.orchestration.integrity`. `verify_reproducibility` rejects an incomplete manifest outright, rebuilds each trial's champion/challenger `StrategyConfig` from its stored hypothesis and the live champion, confirms the rebuilt configs hash to the trial's registered hashes, independently recomputes the holdout window's fingerprint (train/tune/test separation), re-runs `backtest.run_window` from those immutable inputs, and only sets `reproduced=True` if the resulting run lands on the exact content-addressed `run_id` registered for the trial (decisions, orders, fills and the ledger all follow from that, not only the daily-return series this check started with) -- otherwise it fails closed, with a specific, stored, human-readable reason, and the integrity gate REJECTs. `scan_leakage` independently re-derives, from the dataset snapshot's own bars (not by trusting `trader.data.universe`'s cutoff filtering), whether any decision in the re-run used a bar not yet available at its own session's cutoff. `scan_label_maturity` does the same for the 5-session label horizon each matured `decision_outcomes` row depends on. Known limitation: neither scan reconstructs which bar a feature computation actually read, so a leak shape other than "wrong bar for this exact (instrument, session)" is not caught -- see EL-031 | `tests/unit/test_integrity.py` (reproducibility fail-closed on a bad hash, a malformed hypothesis and an incomplete manifest; leakage scan catches a bar available after its own cutoff, is silent when one isn't, and ignores other runs' decisions); exercised end to end against real generations in `tests/integration/test_learning_loop.py`, against the planted C-LEAK/C-CLONE/C-VOL/C-LUCKY scenarios in `tests/integration/test_demo_candidates.py`, and via a live CLI `research generation-run`/`generation-evaluate` smoke test, confirmed by direct sqlite inspection that `reproduced: true, leakage_findings: 0` were independently recomputed, not assumed |
| EL-032 | Medium | `trader.experiments.register`'s duplicate-hypothesis check was a plain check-then-insert across two statements: two concurrent callers could both pass the check before either committed, registering two trials for the same `(generation_id, challenger_config_hash)` -- confirmed with a genuine six-thread race, not a simulated one | Migration `0005` adds a partial unique index on `experiment_events(generation_id, challenger_config_hash) WHERE event='registered'`; `register()` now catches the resulting `IntegrityError` and raises the same `DuplicateHypothesis` the early check raises, so the database itself is the real guard regardless of how the application-level check interleaves | `tests/integration/test_learning_loop_crash_recovery.py::test_two_workers_racing_to_register_the_identical_hypothesis_produce_exactly_one_trial` |
| EL-038 | Medium | `critic.persist`'s existing-findings check was the same plain check-then-insert pattern EL-032 already found in `register()`, never given the same fix: a finding's id is a content hash, so two different generations started over the *same* `paper_run_id`/`as_of` derive identical finding ids and can both pass the check before either commits, and the loser's insert fails `UNIQUE constraint failed: critic_findings.id` uncaught -- found live, not by inspection, when M5 Section 1's new kill/retry acceptance test (Finding 3) ran two real generations over one shared paper run and the survivor CLI process crashed with that exact `IntegrityError` | `persist()` now catches `IntegrityError` per insert and skips it: `critic_findings.id` is already a primary key, and findings are immutable/content-addressed, so a losing insert would have written a byte-identical row anyway -- the same reasoning `register()`'s own `IntegrityError` handling already relies on, applied here without a new migration since the existing primary key is already the right guard | `tests/integration/test_learning_loop_crash_recovery.py::test_one_workers_hard_kill_never_touches_another_active_generation` (already existed for a different purpose; reproduces this race directly since victim and survivor share one paper run) |
| EL-039 | Medium | `experiments.window_reused` was checked in its own read-only transaction, separate from and *before* the later transaction that called `record_verdict` (which inserts the `holdout_windows` row) -- two different, concurrently-evaluating generations over an overlapping window could each see "not yet reused" and each commit a verdict/holdout claim for the same evidence; confirmed live with a genuine race, not a simulated one | `record_verdict` now re-checks `window_reused` *inside* its own atomic unit, serialized by the same write-lock-bump idiom `register()` already uses for its own check-then-insert: whichever generation's `record_verdict` call commits first makes its `holdout_windows` row visible to every later caller's own re-check, so at most one generation's trial can ever claim a given (lineage, overlapping-window) pair. `record_verdict` now returns the `(verdict, failed_gates)` it actually persisted, since it may itself downgrade a caller's pre-computed verdict | `tests/unit/test_experiments.py::test_two_different_generations_racing_record_verdict_over_the_same_window_split_cleanly` (races `record_verdict` directly across 10 concurrent generation pairs; confirmed to fail 3/3 runs pre-fix, pass 5/5 post-fix, via a deliberate `git stash` A/B against the pre-fix code) |
| EL-040 | Medium | `evaluate_generation` computed Holm's family p-values from each trial's own unverified `running[trial_id]` stored metrics, *before* `integrity.verify_reproducibility` ever ran for any trial -- a single fabricated or simply-wrong stored p-value could influence Holm's ranking and help a different, legitimate challenger look significant by occupying an earlier rank than it actually earned | Every not-yet-judged trial is now verified against its own isolated rerun *first*; its p-value comes from `check.isolated.challenger_base`/`champion_base` (the verified return series) using the registered seed, never from the stored blob. An invalid, missing or non-reproducing trial gets the single most conservative p-value, 1.0 -- it counts toward `family_size` but can never itself be significant, and ties break by `(p_value, trial_id)` so 1.0 always sorts last, never displacing a genuine trial's rank. An already-judged trial's p-value is read back from its own immutable, previously-verified verdict record, never recomputed | `tests/integration/test_learning_loop.py::test_a_tampered_trial_in_a_family_is_forced_conservative_and_cannot_help_another_trial` (a real trial's stored metrics are forged with fabricated daily returns after a real backtest; confirmed caught, forced to p=1.0, and a genuine sibling's rank/threshold unaffected -- confirmed to produce p=9.999e-05 instead of 1.0 pre-fix, via a `git stash` A/B). Both frozen C-LUCKY fixtures unmodified and still pass |
| EL-033 | Medium | `evaluate_generation` had no memory of a trial it had already judged: calling it twice over the same generation (a retried worker, a duplicate request) re-ran `record_verdict` for every trial, appending a second verdict event *and* a second `holdout_windows` row each time -- both the audit trail and holdout consumption would double | Added `trader.experiments.recorded_verdicts()`; `evaluate_generation` now skips re-judging (and re-recording) any trial that already has a verdict event for the generation, returning its existing verdict unchanged | `tests/integration/test_learning_loop_crash_recovery.py::test_duplicate_evaluate_generation_calls_do_not_double_a_verdict_or_its_holdout_row`, `::test_evaluate_generation_is_idempotent_under_repeated_calls` |

## Outstanding
| ID | Sev | Limitation |
|---|---|---|
| EL-005 | Medium | Stamp and paisa rounding, GST base and DP charges are not verified against a contract note; non-synthetic simulation is refused. **Reviewed against public sources, 2026-12-28 (not fixed, `costs.py` unchanged):** delivery STT (0.1%/0.1%), stamp duty rate (0.015%/₹1,500 per crore), SEBI turnover fee (0.0001%), and GST's taxable base (brokerage+exchange+IPFT+SEBI, excluding STT/stamp) all independently corroborated by public rate schedules -- no defect found there. One new, previously unflagged assumption surfaced: Indian stamp duty on securities is statutorily computed on the **aggregate value of securities traded during the day** (Finance Act 2019 stamp-duty reform), not per individual trade; `costs.py:91-115`'s `charges()` is called once per fill, so if the real rule rounds stamp duty once on the day's aggregate rather than per-fill, a multi-fill day could show a small, systematic rounding discrepancy against a real contract note. DP charge's GST-inclusion remains genuinely broker-specific and unverifiable against one official source, as already noted. **Evidence needed:** a real NSE delivery contract note with multiple same-day fills (real, non-synthetic brokerage data -- out of scope for an AI development session per CLAUDE.md invariant 8; the founder would need to supply and this session would only review the reconciliation logic). **Proposed tests, not yet written** (require that evidence first): `test_stamp_duty_rounds_once_on_the_days_aggregate_notional_not_per_fill`; `test_dp_charge_is_or_is_not_included_in_the_gst_taxable_base_per_the_configured_brokers_own_terms`. `FEE_ACCURACY` stays `"unverified"`; `require_fee_scope` unchanged |
| EL-006 | Medium | Exchange charge schedules start 2024-10-01; earlier dates are refused. BSE rates are not modelled. **Reviewed against public sources, 2026-12-28 (not fixed):** the 2026-03 schedule's exchange/IPFT decimal values (`0.000030699`/`0.000000001`) are independently corroborated by two secondary summaries of NSE circular `NSE/FA/73061` (27 Feb 2026, effective 1 Mar 2026) -- the IPFT contribution falling to ₹0.01/crore per side (= `1e-9` as a decimal fraction, exact match) while exchange charges rise to keep trading-member outflow unchanged. The primary circular PDF itself (`nsearchives.nseindia.com`) could not be fetched this pass (host unreachable, consistent with the same issue noted in the provider preflight) -- needs direct confirmation when the host is reachable, or founder-supplied text |
| EL-008 | Low | The trading calendar comes from the dataset; no official NSE calendar, so a missing whole day is undetectable |
| EL-017 | Low | A permanently suspended holding keeps its last close with no age limit (it is flagged stale and blocks buys in paper runs) |
| EL-026 | Low | The API treats whoever holds the session token as the human; there is no user authentication |
| EL-031 | Low, bounded implementation 2026-12-28 | For `StrategyConfig` rule-based decisions, closed by `integrity.scan_feature_provenance` -- see the dated section below. **Still open for any future ML/learned-model decision path**: this module independently re-derives `features/build.py`'s own documented inputs; there is no fitted model, scaler or forecast pipeline in this codebase yet for it to independently re-derive, and no claim is made that one would be covered automatically |
| EL-034 | — | **Fixed.** Originally: the champion alone racked up hundreds of `POSITION_DRIFT`/`SECTOR_DRIFT` risk events over any realistic window, so `risk_violations` was nonzero for essentially every real trial and every demo candidate was rejected at the integrity stage before guardrails/improvement were reached. Fix: `backtest.run_window`'s `risk_violations` now counts only genuinely unauthorized, risk-increasing executions (`trader.orchestration.risk_audit.detect_unauthorized_execution`), not passive drift. Verified through the real pipeline: C-CLONE now reaches `INCONCLUSIVE`/`min_point_estimate_pct` or `materiality_margin_pct`, C-VOL now reaches `REJECTED`/`max_turnover_ratio`, and C-LUCKY's real verdicts now show the challengers blocked by `multiplicity_correction` specifically (see `_C_LUCKY_PASSING_FAMILY`, `docs/C_LUCKY_CALIBRATION.md`). |
| EL-035 | Medium, fixed | `trader.orchestration.integrity._compare_run`'s `_IGNORED_COLUMNS` omitted `risk_seq` (`paper_valuations`), a pointer into the database's own global `risk_events.seq` autoincrement, not a business output -- it legitimately differs between an original run's database and an isolated rerun's fresh database, which have different histories of other runs' risk events ahead of them. This made `verify_reproducibility` fail closed with a false "paper_valuations differs" finding for every run checked against an isolated database with a different risk-event history, even when every actual decision, holding and valuation was byte-identical. Found via a standalone repro isolating the single differing field; fixed by adding `risk_seq` to `_IGNORED_COLUMNS`, matching `paper_views`'s own `skip` set. |
| EL-036 | Medium, fixed | `evaluate_generation` had no handling for the genuine `Conflict` that `uq_experiment_terminal_verdict` (migration 0006) raises when two evaluators race to record a verdict for the same trial -- the loser's `Conflict` propagated out of the whole `evaluate_generation` call instead of resolving to the winner's own persisted verdict, failing the entire batch rather than just that trial | `record_verdict`'s `Conflict` is now caught per trial; the loser re-reads the winner's persisted verdict via `experiments.recorded_verdicts()` and returns it (Holm's step-down is deterministic over a fixed sealed family, so the winner's verdict is correct for the loser too) | `tests/integration/test_learning_loop_crash_recovery.py::test_two_threads_racing_to_evaluate_the_same_generation_return_the_one_persisted_result` (a genuine two-thread race, distinct from the pre-existing sequential duplicate-call tests, which never actually race) |
| EL-037 | Low, fixed 2026-12-26 | Was: `risk.gate.check`'s own per-order sector/gross-cap room calc reads `book.holdings` (the live ledger) but `book.prices` for every instrument *other than* the one currently being ordered stayed at yesterday's close for the whole session, even once that other instrument had itself been bought earlier the same session -- confirmed live on a real backtest (`test_c_vol_...`'s `hold_rank=1` scenario: three ALPHA-sector buys in one session, each individually fine, landed the sector a fraction of a percent over its 25% cap). Fix: `paper.engine.Engine._settle` now threads one running, per-session `marks` dict through every fill (seeded from `previous.marks`, updated with each fill's own executed price the moment it settles), so a later-settling fill's own sector/gross/cash/position check sees every earlier-settling sibling's true price this session -- a not-yet-settled sibling stays correctly invisible, preserving no-lookahead. `risk.gate.check`'s own limits and `risk_audit`'s replay basis are both unchanged in substance; only the book each fill is checked against is now accurate | `tests/integration/test_paper.py::test_a_same_session_gap_cannot_hide_a_sector_breach_from_a_later_sibling_buy` (confirmed to fail pre-fix at ~25.64% true sector exposure, pass post-fix at ~25.00%, via a `git stash` A/B against the pre-fix engine) |
| EL-041 | Low | Residual to EL-037's fix: mid-session, a *traded* instrument's running `marks` entry reflects its own real executed price the moment it fills, but an *untraded* instrument's entry stays at the previous session's close until `_value()` runs its own universe-wide revaluation at session end -- by design (the running `marks` dict only ever updates on an actual fill), not a defect: the session's authoritative, final NAV is always `_value()`'s own end-of-session figure, never an intra-session gate snapshot. Worth knowing before reading risk-gate telemetry mid-session; no code change needed or made |
| EL-042 | Low | Residual to EL-039's fix: the write-lock serialization guarantees at most one generation can *claim* an overlapping window, but does not avoid wasted compute -- both generations' full backtests still run to completion before the race is resolved at verdict-recording time, so the loser's entire backtest cost is spent before its trials are downgraded. Correctness is preserved; efficiency is not optimized. Would need a check earlier in the pipeline (at registration or run time, not only verdict time) to avoid, out of this pass's bounded scope |
| EL-043 | Informational, not a defect | No single-trial generation can realistically clear `evaluate_generation`'s own Holm-adjusted significance bar. `family_size = max(experiments.MAX_TRIALS_PER_GENERATION, len(rows)) = max(20, 1) = 20` always, so even one registered trial must clear a one-sided bootstrap p-value of `0.05 / 20 = 0.0025` to be declared PASSED -- 20x stricter than an unadjusted test. A bounded M5-02 search (the C-SHADOW positive-control search: ~450-combination sweep, a narrower 22-combination sweep, and ~10 further targeted real-p-value probes across incremental-to-extreme field perturbations and short-to-long windows, plus C-LUCKY's own prior ~150-backtest search) found no genuinely distinct real single-trial synthetic backtest anywhere near that bar; the best ever found (p≈0.0296-0.0383) is roughly an order of magnitude short, and longer windows made the edge worse, not better -- consistent with the measured edge being statistical noise, which is exactly what this safeguard is designed to filter out. This is the deliberate, already-accepted (M4-06/M5 Section 1) anti-p-hacking floor working as intended, not a bug, and must not be weakened. Relevant to anyone who next needs a "genuine PASS" fixture: expect to need either a multi-trial generation or an implausibly large effect size, and see `docs/C_SHADOW_CALIBRATION.md` before spending further search budget on a single-trial case | `docs/C_SHADOW_CALIBRATION.md` (Attempts 3-5); `tests/integration/test_shadow.py::_c_shadow_fixture` pins the real pipeline's own INCONCLUSIVE/multiplicity_correction verdict for this fixture as a documented finding |
| EL-044 | Medium, fixed | `shadow.advance()`'s own request-id idempotency check (top of the function) reads the `step` event from the *outer* `services` database, but the step event was being written into the *per-shadow-run isolated* database -- a different SQLite file. A plain, sequential retry with the same `request_id` never found its own prior result, re-ran the whole advance, and only failed on the isolated database's own unique index, raising a spurious `Conflict` instead of returning the cached result. Found by `tests/integration/test_shadow.py::test_advance_is_idempotent_under_the_same_request_id`. Fixed: the `step` event is now written to `services.engine`, matching where `start`/`close` already write and read `created`/`closed` | `tests/integration/test_shadow.py::test_advance_is_idempotent_under_the_same_request_id` |

## M5-02 corrective pass (2026-12-27)
The founder rejected M5-02's first acceptance report and ordered six specific fixes rather than a redesign. EL-043's old C-SHADOW fixture (`tests/integration/test_shadow.py::_c_shadow_fixture`) manually inserted a `"passed"` verdict to exercise shadow mechanics, bypassing only Holm's step -- this is exactly the "direct-PASS workaround" the founder's instruction named and ordered removed. It is retired and replaced by the deterministic C-MECHANISM fixture below; EL-043's own finding (no single-trial generation can realistically clear the Holm floor) stands unchanged.

| ID | Sev | Defect | Fix | Regression test |
|---|---|---|---|---|
| EL-045 | High, fixed | `shadow.verify()` counted `shadow_steps` against the *outer* `services` database, but that table was only ever written to the per-shadow-run *isolated* database both arms shared -- the outer count was always zero, so `verify()` returned `reproduced=True` trivially on every call, whether or not anything had actually been advanced. It was never actually replaying anything | `shadow_steps` now lives in the outer `services` database for real (alongside `shadow_events`, matching EL-044's own fix), written atomically with the `step` event in one transaction; `verify()` reads it from there. See EL-046 for the deeper rework this motivated | `tests/integration/test_shadow.py::test_verify_fails_closed_on_a_planted_incorrect_nav`, `::test_verify_fails_closed_on_a_missing_arm` |
| EL-046 | High, fixed | Three compounding gaps, found together while implementing the founder's six-point corrective instruction: (1) `check_eligibility` trusted a stored `"passed"` verdict event at face value -- a manually-inserted, legacy, or tampered verdict would pass every check (1-4) that only re-verifies the *backtest*, never the *verdict*. (2) `shadow.advance()` passed an absolute session count (`target_index - start_index + 1`) as `PaperService.advance`'s *relative* `sessions` argument, so a retry or a second call re-advanced each arm by the full distance again instead of only its remaining distance -- 5 then 5 could land anywhere except 10. (3) Champion and challenger shared one database/risk ratchet within a shadow run (matching `backtest.run_window`'s own paired-trial design, which is correct for a single trial but wrong here): a risk halt in one arm would leak into the other's risk state | (1) `check_eligibility` now independently re-derives the verdict from the isolated rerun's own verified metrics -- recomputing `Metrics`, re-running `evaluate_gates`, and re-checking the raw bootstrap p-value against the single-trial Holm floor -- never trusting the stored event. (2) `advance()` now persists an immutable `target` event (new `shadow_events` type, unique per `(shadow_run_id, request_id)`) before touching either arm, then advances each arm only by `target_index` minus *that arm's own* current position, read from its own database. (3) Champion and challenger now get fully separate, persistent databases (`shadow/<run_id>/champion/`, `.../challenger/`); `shadow_steps`/`shadow_events` moved to the outer database as a cross-arm summary (see EL-045) | `tests/integration/test_shadow.py::test_a_manually_inserted_pass_is_refused`, `::test_an_inconclusive_trial_is_refused`, `::test_5_plus_5_equals_exactly_10_sessions`, `::test_one_arm_advancing_ahead_before_a_crash_resumes_at_the_exact_persisted_target`, `::test_kill_and_retry_of_the_same_request_id_resumes_the_exact_target`, `::test_a_planted_halt_in_one_arm_leaves_the_other_unaffected` |
| EL-047 | Informational, not a defect | Point 2's own positive-control requirement (a deterministic, explicitly planted synthetic signal/regime where a bounded challenger has a strong persistent advantage) could not be made to clear the real gates' separate materiality floor (`min_point_estimate_pct=2.0%`) at the same time as the Holm-adjusted significance floor, given this strategy's own `trend_100>0` trend-following eligibility filter and the gates' fixed ~1-year minimum window. A deterministic sweep (not a random-seed search) found a genuine Pareto frontier: configurations clearing the Holm floor topped out around 1.2-1.4% excess return; configurations reaching 2%+ needed a concentration of magnitude that failed the Holm floor instead. The frozen C-MECHANISM fixture (one strong, nine weak planted instruments, distinct sectors to avoid a `max_sector_pct` artifact) lands at `raw_p_value=0.0019` (clears the `0.0025` Holm floor) but `excess_return_pct≈1.25%` (fails `min_point_estimate_pct`) -- a genuine mechanism test, reported as instructed, never alpha evidence | `docs/C_SHADOW_CALIBRATION.md` (new section); `tests/integration/test_shadow.py::test_the_mechanism_fixture_is_frozen_and_pinned` |

## M5-02 outstanding items 1-3 addressed (not yet founder-accepted), 2026-12-27
Local checkpoint commit `9fef6ed` ("M5-02 implementation checkpoint ... NOT ACCEPTED") preserves the
six-point corrective pass above exactly as it stood. This section documents a further, still-uncommitted-
beyond-checkpoint pass addressing the three items the founder separately called out as outstanding: shadow
serialization (item 1), eligibility provenance (item 2), and a `StrategyConfig(target_weight=0.08)` positive
control (item 3). No gate relaxed, no commit beyond the checkpoint, no push.

| ID | Sev | Defect/finding | Fix | Regression test |
|---|---|---|---|---|
| — | Fixed | **Item 1:** `shadow.advance()`/`close()` had no cross-process mutual exclusion -- two concurrent callers (same or different `request_id`, or a `close()` racing an in-flight `advance()`) could each read the same "current position" before either wrote, double-advancing past the intended target, or tear a run between a completed advance and its later close | Added `shadow._shadow_run_lock`, an `fcntl.flock` (exclusive, blocking) on a per-shadow-run lock file. Held across the whole of `advance()` and `close()`, and across `start()`'s own creation section. `fcntl.flock` serializes by open file description, so it blocks both cross-thread and cross-process callers identically | `test_concurrent_advance_calls_with_the_same_request_id_never_overshoot`, `test_concurrent_advance_calls_with_different_request_ids_never_overshoot`, `test_close_cannot_race_an_in_flight_advance` |
| — | Fixed | **Item 1 (continued):** `shadow.verify()` treated an empty `shadow_steps` summary as trivially `reproduced=True`, even if one or both arms' own databases showed sessions already advanced -- a crash between an arm advancing and the later, separate write of the cross-arm summary would be indistinguishable from a run that genuinely never advanced | `verify()` now checks each arm's own `paper_steps` table directly whenever the summary is empty; if either arm shows nonempty progress, it fails closed with a reason naming which arm and how many sessions, instead of returning a false `reproduced=True` | `test_verify_fails_closed_on_an_empty_summary_with_nonempty_arms` |
| — | Fixed | **Item 2:** `check_eligibility`'s re-derivation (EL-046 point 1) independently re-checked the *backtest* but still trusted that the stored verdict's generation had actually gone through Holm's real sealed-family judging -- a verdict recorded directly via `experiments.record_verdict` on an unsealed generation, or a raw `experiment_events` row inserted without ever calling `record_verdict` (so no `holdout_windows` claim exists), would pass every prior check. Also, the single-trial Holm floor was computed against a fixed `MAX_TRIALS_PER_GENERATION=20` floor rather than the trial's own actual family size, which is stricter whenever a real family exceeds 20 | `check_eligibility` now requires `experiments.is_sealed(generation_id)`, requires the trial's own `holdout_windows` row to exist (proof it went through `record_verdict`, not a bypass), requires `data_kind == SYNTHETIC` and the `synthetic-test-v2` risk policy specifically, and re-derives the Holm floor from `max(MAX_TRIALS_PER_GENERATION, experiments.trial_count(generation_id))`, with a stored/actual family-size consistency check. All four new refusals end in "the stored verdict cannot be trusted as genuine" (or an independently worded data_kind/policy reason) | `test_a_statistically_significant_but_unsealed_verdict_is_refused` (p≈1e-4, far below even the old fixed floor, still correctly refused), `test_a_sealed_generation_without_a_holdout_claim_is_refused` |
| EL-048 | Informational, not a defect | **Item 3:** the founder's new positive-control design (champion `max_names=3` holding only the 3 strongest of 10 synthetic instruments, challenger `max_names=10` holding all of them, every instrument given non-negative drift forever so none ever falls out of the `trend_100>0` eligibility filter, both at `StrategyConfig(target_weight=0.08)` per the founder's instruction rather than the 10% default) produces a large, genuinely significant effect (`raw_p_value≈9.999e-05`, far inside the Holm floor `0.0025`) but is rejected on a *different* gate than C-MECHANISM: `failed_gates=['max_turnover_ratio']`, measured `turnover_ratio≈2.324` against the gate's `max_turnover_ratio=1.0` cap. Root cause: holding 10 names instead of 3 at the same flat per-name weight roughly triples total capital turned over per rebalancing cycle relative to the champion's own turnover, independent of how profitable the extra names are. Run exactly once through the real `register -> backtest.run_window -> evaluate_generation` lifecycle, no sweep, no threshold change, reported as the measured bottleneck per the founder's own fallback instruction. Retroactively relabeled 2026-12-28 as the **turnover-rejection control**, now that a separately-designed, equal-exposure selection fixture exists for contrast (see below) | `docs/C_SHADOW_CALIBRATION.md` (new section); `tests/integration/test_shadow.py::test_the_positive_control_fixture_is_frozen_and_pinned`, `::test_the_positive_control_trial_is_refused_for_shadowing_without_any_bypass` |

## Founder follow-up (2026-12-28): C-SELECTION, a genuine stock-selection fixture

Further, still-uncommitted-beyond-checkpoint work on top of the section above: a *separately frozen*
positive-control fixture that plants a persistent stock-**selection** advantage rather than
EL-048/C-POSITIVE-CONTROL's capital-**deployment** one -- champion and challenger hold the same number of
positions at the same flat `target_weight=0.08`, differing by exactly one allowed `StrategyConfig` field
(`max_vol`, never `max_names` or `target_weight`). No gate relaxed, no commit beyond the checkpoint, no push.
Run once through the real lifecycle; result is `REJECTED` (not `PASSED`), reported as instructed, with no
further parameter adjustment attempted afterward.

| ID | Sev | Defect/finding | Fix | Regression test |
|---|---|---|---|---|
| — | Fixed | The shared `_record()` test helper in `tests/integration/test_shadow.py` hard-coded a `field="max_names"` hypothesis for every call's `experiments.register(...)`, regardless of which field the caller's actual champion/challenger pair differed by. Harmless for C-MECHANISM and C-POSITIVE-CONTROL (both differ by `max_names`), but building a fixture that instead differs by `max_vol` exposed it: `evaluate_generation`'s own integrity check re-derives the challenger from the *stored* hypothesis and compares its hash to the one registered, so the wrong stored hypothesis caused a correctly-triggered refusal (`failed_gates=['reproduction']`) before any economic result was even computed | Added an optional `hypothesis` parameter to `_record()`, default `None` (preserving the existing hard-coded `max_names` hypothesis for every existing caller unchanged); a caller whose fixture differs by a different allowed field now supplies its own matching `researcher.Hypothesis`. Test-harness correctness fix only -- no frozen fixture's data, thresholds, or historical result changed; C-MECHANISM and C-POSITIVE-CONTROL's own recorded verdicts were re-verified passing after this change | `tests/integration/test_shadow.py` (all 27 tests in the file, run together, pass) |
| — | Informational, not a defect | **C-SELECTION:** equalizing the number of held positions and the per-name weight between champion and challenger does *not* equalize risk. Champion (`max_names=7, max_vol=0.20`) holds 7 zero-volatility "safe" names; challenger (same config, only `max_vol=0.25`) holds the same count (7) but swaps in 3 persistently higher-momentum, higher-volatility "winner" names (`vol_60` in `(0.20, 0.25]`) for 3 of the weakest safe ones. Real, measured result: `REJECTED`, `failed_gates=['max_drawdown_worsening_pp', 'max_turnover_ratio']` -- both guardrails fail together, not one. The raw p-value (0.0033) also does not clear the single-trial Holm floor (0.0025) here, unlike C-POSITIVE-CONTROL's overwhelming significance. The volatility *character* of the selected names, independent of any added capital or headcount, is what the real pipeline rejects on | `docs/C_SHADOW_CALIBRATION.md` (new section); `tests/integration/test_shadow.py::test_the_selection_fixture_is_frozen_and_pinned`, `::test_the_selection_trial_is_refused_for_shadowing_without_any_bypass` |

## Founder follow-up (2026-12-28): EL-031, a bounded independent feature-provenance verifier

Further, still-uncommitted work on top of checkpoint `9b840cb`: closes EL-031 for `StrategyConfig`
rule-based decisions only. No threshold, strategy, risk limit, or existing verdict changed. The frozen
C-MECHANISM/C-POSITIVE-CONTROL/C-SELECTION fixtures above are untouched and were re-verified passing
after this change (`tests/integration/test_shadow.py`, all 27 tests, twice -- see
`docs/SESSION_HANDOFF.md` for a one-off concurrency-test flake observed on one of the two runs,
reproduced not to be caused by this change).

| ID | Sev | Defect/finding | Fix | Regression test |
|---|---|---|---|---|
| EL-031 | Low, implemented | `integrity.scan_leakage`/`scan_label_maturity` never reconstructed which specific bar a feature computation actually read, so a leak confined to a feature's own cross-session lookback (as opposed to a decision's own current-session bar) would not have been caught by either -- a structural mitigation (every lookback bar also goes through `MarketIndex.visible_bar`'s cutoff gate, confirmed by direct reading of `features/build.py`), never independently re-checked per trial | Added `trader.orchestration.integrity.scan_feature_provenance`: re-derives `mom_126_5`, `trend_100`, `vol_60` and the session's `regime_on` index directly from the dataset snapshot's own bars and corporate actions, in code that never calls `features.build.compute` or `data.universe.MarketIndex` (a separate point-in-time gate, a separately-coded back-adjustment, separately-coded window/momentum/volatility math), and compares the result against what each decision's own `detail_json` actually stored -- `BLOCKED` (excluded) candidates included. Folded into the existing `leakage_findings` count at both call sites (`learning_loop.evaluate_generation`, `shadow.check_eligibility`) exactly as `scan_label_maturity` was folded in alongside `scan_leakage` -- no new gate, no new threshold. Numeric comparison (`_el031_values_match`): both sides `None` match; one side `None` and the other a number never match (CLAUDE.md invariant 3 makes "missing" a distinct state, not "close to zero"); a non-finite present value never matches anything; two present values match under `math.isclose(rel_tol=1e-10, abs_tol=1e-12)`, tight enough to always catch the planted defects below (each moves a feature by at least a percent) while absorbing only genuine float-summation-order noise between this module's own loop and `statistics.fmean`/`statistics.stdev` | `tests/unit/test_feature_provenance.py` (14 tests): a clean control agreeing with the real `features.build.compute` on a genuine drifting price path; a late-available lookback bar inside the 100-session window; a true data gap in the same window (direct `trend_100 is None` assertion, CLAUDE.md invariant 3); a wrong 125- vs 126-session calendar offset in momentum; a 2-for-1 split announced after the decision's own cutoff; directly tampered `detail_json` evidence with no data defect at all; a `BLOCKED`/excluded candidate's tampered values still caught; a `regime_on` mismatch against the independently-recomputed eligible cohort. Two of these (the late bar and the direct tamper) also assert `scan_leakage` finds nothing on the identical row, demonstrating the concrete gap this closes rather than only asserting it in prose. `_el031_values_match` itself has 6 further unit tests (both missing, one missing, near-zero, harmless rounding, material difference, non-finite) |
| — | Measured, not a defect | **Performance overhead:** on the real C-MECHANISM fixture's challenger run (10 instruments, 500 decision rows), `scan_feature_provenance` averaged **~126 ms/call** versus **~3.4 ms/call** for the pre-existing `scan_leakage` + `scan_label_maturity` combined (20-iteration average, one real backtest's rows, not a synthetic microbenchmark). This runs once per not-yet-judged trial per `evaluate_generation`/`shadow.check_eligibility` call, bounded by `MAX_TRIALS_PER_GENERATION`, not in any hot per-decision loop; not re-measured against a larger universe or longer window | measured directly against a real fixture via a scratch script, not estimated |

**Scope, stated plainly:** `StrategyConfig` is the only decision path in this codebase today, so
"every feature a decision depends on" and "every feature `features/build.py` computes" are the same
set -- this closes EL-031 completely for that path. It does **not** independently re-derive anything
about a fitted model, scaler, or forecast pipeline, because there is no learned-model decision path in
this codebase yet to re-derive; no claim is made that a future one would be covered automatically. See
`docs/M5_03_READINESS.md` §1 (now updated) and `trader.orchestration.integrity`'s own module docstring.

## Founder follow-up (2026-12-28): EL-031 corrective pass, three review findings

Further, still-uncommitted work on top of the 360-test EL-031 checkpoint above. Addresses exactly the
three findings below; no strategy, risk limit, or evaluation threshold changed; no existing historical
verdict changed; M5-02 remains unaccepted.

| ID | Sev | Defect/finding | Fix | Regression test |
|---|---|---|---|---|
| EL-031 | Low, fixed | **Finding 1 (dividend adjustment):** `_el031_adjusted_close`'s dividend branch selected the latest *raw* bar before `ex_date` as the cum-dividend reference close, regardless of whether that bar was itself cutoff-visible by the decision being checked -- a late-arriving or restated close could silently become the reference even though it was no more knowable than the dividend action itself | The reference-close search now also requires `_el031_visible_close(...)` to be non-`None` for the candidate session, falling further back (session by session) to the latest one that genuinely is visible; `continue`s (contributes no factor) if none exists at all | `tests/unit/test_feature_provenance.py::test_dividend_reference_falls_back_past_a_late_arriving_prior_close` (a more recent, higher raw close is deliberately late; the fixed reference falls back to an older, genuinely visible one -- asserted to differ materially, 0.9 vs 0.95 factor, from what the pre-fix "latest raw bar" selection would have produced) and `::test_dividend_with_no_history_before_ex_date_contributes_no_adjustment` (the one realizable "no reference" case, documented in the test: by construction, a session being adjusted is itself always a trivial reference candidate once it is confirmed visible, so "no reference, dividend still active" is unreachable; a dividend predating all recorded history is the actual edge case, and it also never applies to any session that exists, by the same `ex_date <= session` rule) |
| EL-031 | Low, fixed | **Finding 2 (integrity before Holm):** `learning_loop.evaluate_generation` only ran `scan_leakage`/`scan_label_maturity`/`scan_feature_provenance` *after* Holm's family-wide step-down already used each trial's p-value for ranking. A trial that reproduces cleanly but is independently flagged leaky would still have contributed its own, possibly very significant, genuine p-value to that ranking -- tightening `adjusted_alpha` for every later-ranked, honest sibling -- even though that trial is always rejected afterwards on the leakage gate itself | Moved the leakage/feature-provenance scan into the verification pass, before the p-value decision; a trial that reproduces but has any leakage finding now gets the same conservative `p=1.0` a failed reproduction gets (still counting toward `family_size`), reused verbatim (not recomputed) when gates are evaluated afterward. Cached per run id across trials in one `evaluate_generation` call | `tests/integration/test_learning_loop.py::test_a_leaky_but_reproducing_trial_is_forced_conservative_and_cannot_help_another_trial`: two real, independently-registered and independently-backtested trials, both genuinely reproducing (no forged `running` row, unlike the existing tampered-trial test above); `integrity.scan_leakage` is monkeypatched to report a planted finding for one trial's own challenger run id only. Confirms the leaky trial is forced to `raw_p_value == 1.0`, `holm_rejected is False`, `verdict != "PASSED"`; confirms the honest sibling still lands at `rank == 0` with the family's strictest, unloosened `adjusted_alpha == HOLM_ALPHA / family_size` -- exactly as if the leaky trial had never registered. Historical verdicts (the `already`-judged path) are untouched by this fix and were not re-verified |
| EL-031 | Low, fixed | **Finding 3 (coverage):** `learning_loop.evaluate_generation`/`shadow.check_eligibility` only ever scanned `check.challenger_run_id`'s base arm for feature provenance, never the champion arm or either stressed rerun; and `scan_feature_provenance`'s regime cohort and per-row eligibility check trusted each decision's own stored `action == 'BLOCKED'`/`reason_code` label, which a latent eligibility bug could itself have gotten wrong | `ReproducibilityCheck` now also exposes `champion_run_id`/`champion_stress_run_id`/`challenger_stress_run_id` (from the original, non-isolated rerun); both call sites scan `{champion_run_id, challenger_run_id, champion_stress_run_id, challenger_stress_run_id} - {None}`, deduplicated as a set and cached by run id. Added `_el031_universe_members` (independently re-derives membership from `Dataset.membership`/delisting actions) and `_el031_reason_not_eligible` (independently re-derives the eligibility reason from the module's own recomputed features and the caller's `Eligibility`); `scan_feature_provenance`'s regime cohort and per-row exclusion check are now built from this independent reconstruction, with any disagreement against the stored label/`reason_code` reported as its own finding. A `detail_json` key wholly absent (`_EL031_MISSING`) is now reported as *missing required evidence*, distinct from a key present but explicitly `null` (compared via `_el031_values_match`'s own `None` handling, a legitimate CLAUDE.md invariant-3 case) | `tests/unit/test_feature_provenance.py`: `::test_catches_an_independently_eligible_instrument_wrongly_stored_as_blocked`, `::test_catches_a_reason_code_mismatch_against_independent_eligibility`, `::test_catches_an_instrument_that_should_have_been_excluded_but_was_not`, `::test_distinguishes_a_wholly_missing_feature_key_from_an_explicit_null`, `::test_scanning_only_the_challenger_run_id_would_miss_a_champion_only_defect` (demonstrates, at the `scan_feature_provenance` level, why scanning more than one run id matters; the real multi-arm dedup itself is exercised against genuine backtest run ids by the existing `tests/integration/test_shadow.py` suite, confirmed unbroken by this change -- 26/27 passing plus one pre-existing, order-dependent flake unrelated to this pass, confirmed passing 3/3 in isolation, `failed_gates=['reproduction']` which this pass's code never touches) |
| — | Measured, not a defect | **Performance overhead (corrective pass):** `scan_feature_provenance`'s expanded scope (membership/eligibility reconstruction on top of the first pass's feature re-derivation) measured at **~3.2 ms/call** (20-iteration average) against a synthetic scratch fixture of 20 instruments, 300 sessions of flat bars, one decision row per instrument (20 rows/session) -- not the same fixture size as the first pass's ~126 ms/call figure (10 instruments, 500 decision rows from a real backtest), so the two are not directly comparable; re-measure against a real fixture before relying on either for capacity planning. Still runs once per not-yet-judged trial per run id (now up to 4 per trial, deduplicated), bounded by `MAX_TRIALS_PER_GENERATION`, never in a per-decision hot loop | measured directly via a scratch script, not estimated |

Targeted regressions only this pass (`tests/unit/test_feature_provenance.py` -- 21 tests, all passing;
`tests/unit/test_integrity.py` -- 6 tests, unaffected, all passing; `tests/integration/test_learning_loop.py`
-- 8 tests including the new leaky-sibling regression, all passing; `tests/integration/test_shadow.py`
rerun to confirm the Finding 3 call-site change there did not regress it, 26/27 passing plus the one
pre-existing flake noted above). `ruff check` and `uv run mypy src` both clean on every changed file. The
full suite was **not** rerun this pass, per instruction. M5-02 remains unaccepted.

## Founder follow-up (2026-12-28): EL-031 final bounded correction

Further, still-uncommitted work on top of the corrective pass above. Fixes a bug in that pass's own
Finding-3 implementation (below), adds a cohort-completeness check, and expands leakage/label-maturity
scanning to all four run arms. No strategy, risk limit, or evaluation threshold changed; no existing
historical verdict changed; M5-02 remains unaccepted.

| ID | Sev | Defect/finding | Fix | Regression test |
|---|---|---|---|---|
| EL-031 | Low, fixed | **EXIT/NOT_IN_UNIVERSE vs. BLOCKED conflation:** the corrective pass's own membership/eligibility check (Finding 3 above) treated *any* independently-found exclusion reason on a current member as requiring a stored `BLOCKED` action. But `trader.signals.baseline.decide` only ever emits `BLOCKED` for an instrument still `in members` that failed eligibility; a *held* instrument that has dropped out of the universe entirely (`iid not in members`) is correctly emitted as `EXIT`/`reason_code="NOT_IN_UNIVERSE"`, never `BLOCKED` -- these are mutually exclusive by the production code's own branch order (confirmed by direct reading of `signals/baseline.py`). The prior check would have wrongly flagged every ordinary, legitimate `EXIT`/`NOT_IN_UNIVERSE` row as "should have been excluded" | `scan_feature_provenance` now distinguishes `independent_reason == "NOT_IN_UNIVERSE"` (valid only as `EXIT`, for a held position) from `member_excluded` (a current member that failed eligibility, valid only as `BLOCKED`), with separate findings and reason-code checks for each case | `tests/unit/test_feature_provenance.py::test_catches_a_nonmember_incorrectly_treated_as_eligible` (negative: a nonmember stored as `HOLD` is caught) and `::test_a_held_position_that_dropped_out_of_the_universe_is_correctly_not_flagged` (positive: a held, genuinely-dropped-out instrument correctly stored `EXIT`/`NOT_IN_UNIVERSE` produces no finding at all -- the exact case the prior pass's code would have wrongly flagged) |
| EL-031 | Low, fixed | **Cohort completeness:** no independent check existed for a universe member or held position *silently missing its own decision row entirely* -- such an instrument would drop out of the regime index and the ranked cohort with nothing stored to compare and catch | Added a per-session check comparing `members | held_instruments` (held positions independently reconstructed from `paper_valuations.holdings_json` for that `run_id`/`session` -- a non-`decide()`-derived artifact, confirmed by tracing `Engine.step`/`_decide`/`_value`'s call order) against the actual decision rows present; any independently-expected instrument with no row at all is reported. A wholly-missing `paper_valuations` row for a session that has decision rows is itself reported as missing required evidence, never silently treated as "nothing held" (CLAUDE.md invariant 3, generalized) | `tests/unit/test_feature_provenance.py::test_catches_a_member_silently_missing_its_own_decision_row`, `::test_catches_a_missing_paper_valuations_row` |
| EL-031 | Low, fixed | **Coverage gap carried over from Finding 3:** `scan_leakage`/`scan_label_maturity` (unlike `scan_feature_provenance`) were still only ever called on `check.challenger_run_id`'s base arm, never the champion arm or either stressed rerun, at both call sites | Both `learning_loop.evaluate_generation` and `shadow.check_eligibility` now run `scan_leakage`, `scan_label_maturity` and `scan_feature_provenance` over the same deduplicated `{champion_run_id, challenger_run_id, champion_stress_run_id, challenger_stress_run_id} - {None}` set, cached per run id (renamed `integrity_scan_cache`) | `tests/integration/test_learning_loop.py` (8/8 passing, unchanged pass count -- confirms no false positive introduced by scanning the additional arms against real generations) and `tests/integration/test_shadow.py` (27/27 passing) |
| — | **Corrected (2026-12-28): the prior "unresolved, plausibly caused by leaked temp directories" entry was itself a misattribution.** A bounded investigation of every retained test log in this session found that the symptom previously cited for `test_concurrent_start_calls_for_the_same_trial_produce_exactly_one_shadow_run` -- `failed_gates=['reproduction']` -- **does not occur against this test in any retained log.** It traces instead to an unrelated test, `tests/integration/test_demo_candidates.py::test_c_lucky_holm_correction_blocks_a_nominally_significant_near_null_candidate` (`full_backend.log`, 2026-12-26 18:31, `challenger_run_id mismatch` during that test's own independent reproduction check -- unrelated to shadow concurrency, and accompanied by unrelated `test_risk.py`/`test_risk_audit.py` failures in the same run, consistent with a transient, broader environment issue that day, not a shadow-specific one). The one retained log where the concurrent-start test *itself* failed (`full_backend2.log`, 2026-12-26 19:05) shows a different, since-fixed symptom entirely: a `TypeError` in that test's own concurrency-launch helper (at that point named `_start`, invoked with 6 positional arguments against a closure defined to take none) -- a **test-harness bug**, not a `shadow.start()`/reproduction-gate failure; it never reached production code. The current test (read directly, `tests/integration/test_shadow.py:743-763`) uses a differently-structured closure (`_call()`, no arguments) that this exact bug cannot recur against, confirmed by the very next recorded run three minutes later (`recheck_concurrent_start.log`: `1 passed`). **No log anywhere in this session's retained history shows the current implementation of this test ever failing with `failed_gates=['reproduction']`, or with anything else.** The leaked-`tempfile.mkdtemp`-directory theory (`cli.shadow_start`, `shadow.verify()`, the test helper not calling `shutil.rmtree`) remains a real, independently-confirmed code smell on its own merits, but was never tied to an observed failure by any evidence found -- it was a plausible-sounding mechanism proposed without a reproduced failure to explain | The temp-directory leak is worth fixing as independent resource hygiene regardless (not yet done); no flake-specific fix is proposed since no live defect was found to fix | 24/24 unit, 8/8 integration (`test_learning_loop.py`), 27/27 integration (`test_shadow.py`) all passing this pass and every prior pass; no failure of this test reproduced at any point in this session |

Targeted regressions only this pass: `tests/unit/test_feature_provenance.py` -- 24 tests, all passing;
`tests/unit/test_integrity.py` -- 6 tests, unaffected, 30 total passing alongside it;
`tests/integration/test_learning_loop.py` -- 8/8 passing (550s); `tests/integration/test_shadow.py` --
27/27 passing (333s), flake did not reproduce this run but remains recorded above as unresolved. `ruff
check` and `uv run mypy src` (76 source files) both clean on every changed file. The full suite was **not**
rerun this pass, per instruction. M5-02 remains unaccepted (acceptance blocked by the absence of an
authentic, validated PASS-to-shadow witness).

## Founder follow-up (2026-12-28): final readiness correction before RP-1 — snapshot schema-compatibility bug

Self-caught, found while verifying the prior pass's own point-in-time ingestion guardrail (schema v1→v2)
before committing it. Never shipped in any committed version; fixed before the first commit that
introduces the v2 fields.

| ID | Sev | Defect | Fix | Regression test |
|---|---|---|---|---|
| — | High (would have been), caught pre-commit | `trader.data.snapshot.load_snapshot` verified a snapshot's content hash by re-dumping records *after* reconstructing them through today's current Pydantic models (`_rows(getattr(data, name))`). For a v1 snapshot predating the new `provenance`/`announced_at`/`retrieved_at`/`lag_model` fields, that reconstruction fills those fields with their current defaults before re-dumping -- so the recomputed hash includes keys the original write never had, and no longer matches the stored `manifest["content"]` hash. Every genuine v1 snapshot already on disk would have failed `load_snapshot` with a spurious `IntegrityError`, the exact opposite of the "existing snapshots remain... loadable" claim the prior pass's own `SCHEMA_VERSION` comment made (that claim covered the *identity* hash correctly, but not this separate *content* verification step) | Content verification now hashes the raw rows exactly as read from each snapshot's own parquet files, before any Pydantic reconstruction -- comparing stored bytes to stored hash, never today's model's idea of what the row should look like. Reconstruction into the current in-memory schema (new fields, with defaults) happens only *after* this verification passes. Added `_SUPPORTED_SCHEMA_VERSIONS` and an explicit unsupported-version rejection (previously, an unrecognized `schema_version` string was accepted silently as long as its hash happened to match) | `tests/unit/test_snapshot_schema_compat.py` (3 tests): a hand-built, genuine v1-shaped snapshot (not a v2 write/read round trip) loads with its identity and content fully preserved, and its records correctly upgraded to v2's defaults only after verification; a tampered v1 bar is rejected; an unknown `schema_version` is rejected. Confirmed this regression test actually catches the bug by reverting the fix and rerunning: 2 of 3 tests failed against the pre-fix code with exactly the predicted `IntegrityError`, then passed again once the fix was reapplied |

Also documented: `TimestampProvenance.SOURCE_DECLARED`'s docstring (`domain.py`) now states explicitly that
this value is "a statement of 'unverified,' not a statement of 'trustworthy'" -- it is the default for
every provider shipped so far, including `SyntheticProvider`/`FileProvider`, neither of which claims
real-world provenance at all; a real, licensed provider should declare `ANNOUNCED`/`DERIVED` with the
evidence those require, not rely on `SOURCE_DECLARED` as a way to skip the question.

Targeted regressions this pass: `tests/unit/` + `tests/security/` (239) + `tests/unit/test_timestamp_provenance.py`
(12) + `tests/unit/test_snapshot_schema_compat.py` (3, new) + `tests/integration/test_replay.py` +
`tests/integration/test_research.py` (10) = **264 passed**. `ruff check`/`uv run mypy src` (76 files) clean.
Full suite not rerun, per instruction.

## Founder follow-up (2026-12-28): RP-1 engine completion — M5-03 (approval/promotion) and M5-04 (rollback)

New `trader.promotion` module (append-only `promotion_events` table, migration `0009`), CLI-only
(`promotion approve|rollback|history|current`), never wired into `trader.api`. `approve()` binds one
explicit human approval (`reviewed_by` must start with `"human:"`) to a shadow run's own exact hashes
(champion/challenger config, policy, gates, dataset snapshot, `validation_manifest_hash`), re-verifying
right now -- never trusting a stored row -- that the trial's verdict is `PASSED`, that this shadow run
has not already been promoted, and that `shadow.verify()`'s own isolated-rerun-and-compare still reports
`reproduced=True`; any failure raises `Conflict` with the specific reason and writes nothing. `rollback()`
reverts the single most recent, not-yet-rolled-back promotion to whatever champion config hash was active
immediately before it, as one new `'rolled_back'` event -- it never edits or deletes the `'approved'` row
it reverses (confirmed byte-for-byte unchanged by a dedicated regression). `current_champion_config_hash`
is a read model of the approval history only: every CLI/API command that loads a champion still loads it
from its own configured strategy file regardless, exactly as before this module existed -- wiring a
promoted hash into what the engine actually runs next is deliberately not built here, pending founder
review.

Per instruction, M5-02 remains unaccepted (no genuine `PASSED` witness exists anywhere in this codebase),
so `tests/integration/test_promotion.py`'s 9 tests exercise the real, public `approve()`/`rollback()`
entry points against a real, test-only-created shadow run -- built the same documented way
`test_shadow.py`'s own `_start_bypassing_eligibility` already does (mirroring `shadow.start()`'s internal
steps, skipping only `check_eligibility`), with a directly-inserted `"passed"` verdict. `approve()` and
`rollback()` themselves are never bypassed or monkeypatched; every check they actually perform runs for
real against real `PaperService` runs. This positive-mechanics testing stays strictly in a test-only
context, per instruction -- no eligibility bypass of any kind exists in `trader.promotion`,
`trader.cli`, or `trader.api`.

Also corrected: the roadmap (`docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md`, prior pass) and the two documents
it was copied from (`docs/EXPERIMENT_DESIGN.md` §5, `docs/IMPLEMENTATION_PLAN.md`'s "First demo" script)
all claimed C-VOL "passes". Per EL-034 above, C-VOL's own real verdict is `REJECTED` on
`max_turnover_ratio` -- a rejection control demonstrating the turnover guardrail, not a passing
candidate. All three now say so and note that a separate, clearly-labeled demo trial is what reaches
`PASSED`.

Targeted regressions this pass: `tests/unit/` + `tests/security/` + `tests/integration/test_promotion.py`
(9, new) + `tests/integration/test_services_db_api.py` + `tests/integration/test_shadow.py` +
`tests/integration/test_replay.py` + `tests/integration/test_research.py` = **312 passed**.
`ruff check`/`uv run mypy src` (78 files) clean. Full suite not rerun, per instruction. See
`docs/ENGINE_READINESS_MATRIX.md` for what this leaves implemented, verified, and blocked.

## Founder follow-up (2026-12-28): bounded RP-1 engine integration pass — hardened approval, resolved-run binding, activation

Builds directly on the pass above (commit `fc3c498`), per explicit instruction to harden it further
rather than replace it. `trader.promotion.approve()` no longer trusts a stored `"passed"` string at
all: it now requires the shadow run to be closed and non-empty, independently re-derives the trial's
eligibility by calling the real `shadow.check_eligibility()` against a fresh isolated rerun, and
independently re-verifies reproducibility via a fresh call to `shadow.verify()` — the same real
functions `trader.shadow` has always exposed, called for real, never a cached or stored verdict.
Inside its own atomic write transaction, `approve()` now also rejects a duplicate approval of the same
shadow run and, separately, a **stale-champion** approval: if the currently active champion (the most
recent prior promotion, or the baseline if none) no longer matches the champion hash this shadow run
was actually built against, the approval is refused with the specific reason, closing a TOCTOU gap
where a shadow run built against a superseded champion could otherwise still be approved.

New migration `0010` adds four nullable columns to `promotion_events`
(`new_resolved_run_id`/`new_resolved_shadow_run_id`/`prior_resolved_run_id`/
`prior_resolved_shadow_run_id`) so every promotion binds not just to a hash but to the exact
`paper_runs` row (inside the relevant shadow run's own per-arm database) that hash was computed from.
This is what makes `rollback()`'s restored "prior" champion always resolve to a real run — including
the very first promotion's own baseline, which previously had no real run to point back to and would
otherwise have had to be `null`.

New `resolve_champion_strategy()` reads a promotion's pinned run back, re-derives the `StrategyConfig`'s
own hash from that run's stored config, and raises `Conflict` on any mismatch — tamper/corruption
detection, not a trusted stored hash; confirmed by directly corrupting a pinned run's `config_json` in
a throwaway per-arm database and observing the real refusal (`test_resolve_champion_strategy_rejects_a_tampered_pinned_run`).

New `activate_in_new_paper_run()` — a deliberately separate, explicit human action, never auto-run from
`approve()` (CLAUDE.md invariant 5: only a human approves, and now, separately, only a human activates)
— resolves the active champion's hash-verified strategy and starts one new, purely additive synthetic
`PaperService` run. Confirmed that activation creates zero rows in any existing run's ledger or risk
tables and leaves every pre-existing `paper_runs` row untouched
(`test_activation_leaves_every_existing_run_ledger_and_risk_state_untouched`). New CLI command
`promotion activate`.

`tests/integration/test_promotion.py` rewritten to 17 tests. Because `approve()` now genuinely
re-derives eligibility, and no real register → backtest → `evaluate_generation` trial in this codebase
has ever produced an authentic `PASSED` verdict, `approve()`'s real, unmonkeypatched path necessarily
and correctly refuses every real trial right now — this is tested directly and honestly
(`test_approve_refuses_an_ineligible_trial_honestly`), not worked around. The other mechanics (closed/
empty/duplicate/stale/human-reviewer checks, the write-phase binding itself, rollback, and activation)
are exercised using a new test-only technique, modeled on `test_learning_loop.py`'s own existing
`monkeypatch.setattr(integrity, "scan_leakage", ...)` precedent: `monkeypatch.setattr(shadow,
"check_eligibility", ...)` / `monkeypatch.setattr(shadow, "verify", ...)` inside the test file only,
letting `approve()`'s own real write-phase logic run unmodified. No eligibility bypass, trusted-verdict
shortcut, or fabricated `PASSED` exists in `trader.promotion`, `trader.cli`, or `trader.api` — the same
invariant the `fc3c498` pass already held, now true of code that is strictly harder to satisfy.

Also corrected this pass, per explicit instruction: `docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md`'s RP-1
acceptance criteria previously required producing "one genuine synthetic demo trial reaching `PASSED`."
That requirement is removed — no further calibration search is required or in scope for the v0.1
research preview. The pipeline's honest rejection/inconclusive outcomes (C-LEAK rejected, C-CLONE
inconclusive, C-VOL rejected on `max_turnover_ratio`, C-LUCKY blocked by `multiplicity_correction`) and
the resulting blocked promotion are themselves the demonstration the preview reports; manufacturing a
`PASSED` verdict to exercise the UI would misrepresent that. `docs/ENGINE_READINESS_MATRIX.md` rewritten
to reflect the hardened design and this framing. ML remains research-only throughout (D-14); no model
promoted or activated, no risk limit or validation threshold changed, no real market data fetched.

Also cleaned up this pass: 357 leaked `edgeloop-isolated-rerun-*`/`edgeloop-shadow-verify-*` throwaway
temp directories (771 MB) left behind by `trader.orchestration.integrity.build_isolated_services` and
`trader.shadow.verify()` across this session's test runs — both functions document the caller as owning
their lifecycle but neither function, nor any test calling them, has ever cleaned them up. This is the
likely mechanism behind the `ENOSPC` disk-exhaustion incident earlier this session. Removed only
directories matching those two specific prefixes; nothing else in the system temp directory was
touched. This is a cleanup of accumulated byproducts, not a code fix — the underlying leak in
`build_isolated_services`/`shadow.verify()` is a known, documented, caller-owned lifecycle choice, not
corrected here (out of this pass's bounded scope).

Targeted regressions this pass: `tests/integration/test_promotion.py` (17) +
`tests/security/test_boundaries.py` (reran) + `tests/integration/test_services_db_api.py` (reran) =
**37 passed**. `ruff check`/`uv run mypy src` (all touched files, then full `src` tree) clean. Full
suite not rerun this pass, per instruction (reusing the prior pass's full-suite evidence, 312 passed).
No risk limit or validation threshold changed; no real market data fetched; no real strategy activated
(only new synthetic paper runs); nothing pushed. See `docs/ENGINE_READINESS_MATRIX.md` for the final
implemented/verified/blocked breakdown.

## Founder follow-up (2026-12-29): UI-06 and RP-2 -- research terminal redesign, Approval Centre, Settings

Proceeded from `001125a` with UI-06 and RP-2, per founder instruction: the synthetic engine checkpoint
is sufficient to begin UI work; M5-02/03/04 remain not accepted and this pass changes nothing about
that. No engine, risk, validation or promotion code was touched.

1. **Approval Centre (UI-06), read-only.** New `frontend/src/views/ApprovalCentre.tsx` against three
   new, strictly read-only backend routes (`GET /api/v1/promotion/history|current|shadow/{id}/eligibility`,
   `src/trader/api/app.py`). The eligibility route re-derives a verdict from scratch via the same
   `shadow.check_eligibility`/`shadow.verify` calls `promotion.approve()` itself uses, and always tears
   down its own throwaway isolated-rerun database in a `finally` block, regardless of outcome -- the
   earlier RP-1 pass's temp-directory leak was traced to exactly this class of call never cleaning up.
   No mutating route exists for approve/rollback/activate anywhere in the API, by design;
   `tests/integration/test_promotion_api.py` (23 tests) asserts this directly across every HTTP verb and
   every promotion path, read-only ones included.
2. **Full design-system rewrite.** `frontend/src/styles.css`: graphite palette, light/dark via
   `[data-theme]`/`prefers-color-scheme`, restrained teal/amber/red semantic accents, tabular numerals,
   `prefers-reduced-motion` respected. New shell in `App.tsx` (sidebar + sticky topbar, now seven
   sections, collapses under ~56rem). New shared primitives in `common.tsx` (`Panel`, `StatGrid`/`Stat`,
   tone-aware `Badge`, `useTheme`). Existing views restyled onto these primitives with no change to
   their data flow or API calls. `docs/DESIGN_SYSTEM.md` rewritten to describe what was actually built
   (the prior version was an unimplemented aspirational spec with a different, never-built palette and
   keyboard-shortcut scheme).
3. **Settings view, new.** Theme choice, dataset/rights-policy listing, and an explicit statement that
   there is no file upload/export or broker-connection control anywhere in this UI, by design, matching
   CLAUDE.md's deny-by-default data-rights invariant and the no-live-execution invariant.
4. **Honest test-coverage adjustment.** `App.test.tsx`'s risk-state assertion updated from `getByText`
   to `getAllByText` since risk state is now deliberately shown in two places (the persistent topbar and
   Command Centre's own panel) -- a verified, intended UI change, not a loosened assertion.
5. **Browser verification.** Real Playwright walkthrough at 1440x900 covering every view. Both themes
   and a responsive breakpoint checked. Screenshots saved to `docs/screenshots/ui06-rp1/`.
6. **`navPath` filled in (2026-12-29 follow-up).** The `TODO(human)` stub in `CommandCentre.tsx` was
   implemented: straight segments, evenly spaced x, inverted NAV scaling, flat series centred, empty
   path for invalid input. Six tests added. Verified live against a synthetic 40-session paper run.

No new trial was run to reach a genuine PASSED verdict this pass, per instruction. No risk limit or
validation threshold changed. No real market data fetched. No real strategy activated. Nothing pushed.

Verification record: `npm --prefix frontend test` (12/12), `npm --prefix frontend run build` (tsc +
vite) both clean. `uv run ruff check`/`uv run mypy src` clean (79 files). Targeted backend regressions:
`test_promotion_api.py` (23, new) + `test_api_access.py` (14) + `test_boundaries.py` (reran) +
`test_services_db_api.py` (reran) + `test_promotion.py` (17) = 91 passed. Full suite not rerun this
pass (no backend logic changed beyond the three new read-only routes, already covered above).

## Founder follow-up (2026-12-29): RP-3 and RP-4 -- release packaging, security and licensing audit
Proceeds from `d2a8a7f`. No order endpoint, broker credential, real market data, or threshold
change. Not pushed anywhere.

1. **Launcher: `edgeloop status`/`stop` added.** `src/trader/cli/launcher.py`: `start` writes a
   PID+port lock file; a second `start` against the same data directory is refused rather than
   contending for the same database, and a lock left by a dead PID self-heals on read.
   `stop`'s graceful-shutdown wait/escalation is left as a founder `TODO(human)`.
2. **Backup/restore added.** `src/trader/cli/backup.py`, via SQLite's own online backup API
   (safe while a server runs); restore refuses a non-empty target without `--force` and
   re-verifies the audit chain automatically.
3. **One real dependency finding, triaged.** `lightgbm` 4.7.0 has CVE-2026-92786 (out-of-bounds
   write parsing a crafted model file); no fixed version exists yet. Accepted: EdgeLoop only
   loads models it trained itself locally. See `docs/SECURITY_AUDIT_RP4.md`.
4. **Secrets, other dependencies, licensing: clean.** No secret ever committed across 40 commits;
   `npm audit` zero findings; no GPL/AGPL in the full dependency closure.
5. **D-11 (code ownership) and D-12 (git remote) stay open.** Both are explicit founder acts;
   this audit does not and cannot resolve them. See `docs/RELEASE_CHECKLIST.md`.
6. **Fresh-clone and restore drills, both real.** A literal `git clone --local`, documented
   README steps only, then `status`/duplicate-launch/`backup`/`restore` reverified on it; a
   separate restore drill into an isolated synthetic workspace reproduced the exact run and an
   intact audit chain.

`CHANGELOG.md` and `docs/SESSION_HANDOFF.md` are deliberately left unedited this pass -- per
instruction, respecting the prior segment's denied edits there rather than retrying.

## Founder follow-up (2026-12-29): `stop()`'s `TODO(human)` filled in

Proceeds from `5bbfc40`. The lock now carries a pid+start-time fingerprint so a reused pid is
treated as stale rather than signaled; `stop` sends one SIGTERM, polls against a monotonic
deadline, and clears the lock only if it still names the pid just stopped (so a concurrent
`start`'s newer lock is never removed). It never escalates to SIGKILL -- a timeout raises
`ShutdownTimeout` and leaves the lock in place rather than lying that the server stopped.
Verified against a real subprocess (clean exit, repeated `stop`, an ignored-SIGTERM timeout)
and a live `start`/`status`/`stop`/repeated-`stop` drill in an isolated synthetic workspace,
audit chain intact afterward. `src/trader/cli/launcher.py`, `src/trader/errors.py`,
`tests/integration/test_launcher.py`.
