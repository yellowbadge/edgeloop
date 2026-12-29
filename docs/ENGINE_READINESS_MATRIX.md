# Engine Readiness Matrix

Written for: the founder, as the RP-1 review artifact requested alongside M5-03/M5-04. Status as of
2026-12-28, local commit pending (not pushed). Research and paper trading only throughout — no order
endpoints, order-capable credentials, or live execution exist anywhere in this codebase
(CLAUDE.md invariant 1).

Three statuses are used below, deliberately not two:
- **Implemented** — the code exists and runs.
- **Verified** — implemented, and exercised against real mechanics (a real `PaperService` run, a
  real backtest, a real database), not only against hand-built fixtures or mocks.
- **Blocked** — implemented and verified as far as its own mechanics go, but not *accepted*, because
  the thing it depends on has never actually happened for real. Blocked is not broken.

## ML research-only boundary

No learned model is trading, has ever been promoted, or has ever been a champion. The rule-based
`StrategyConfig` (`trader.signals.baseline`) has been champion throughout this project
(D-14, "Rule-based strategy remains champion; no model promoted or activated"), and that remains true
after this pass. `trader.registry` (M3-04) stores Ridge/LightGBM model artifacts — content-addressed,
hash-verified on load, never deserialized through `pickle`/`joblib` — but storage is all it does: it
has no concept of an "active" model, and nothing in `trader.orchestration`, `trader.shadow`, or
`trader.promotion` ever loads a model from the registry to run a decision. `trader.learning` produces
read-only forecasting diagnostics only (M3 acceptance scope); it does not connect to a live or
paper-traded decision path. This pass does not change that boundary in any way.

## Workflow matrix

| Workflow | Status | Evidence |
|---|---|---|
| Data ingestion, snapshot content-addressing, schema compatibility (v1↔v2) | **Verified** | `tests/unit/test_snapshot_schema_compat.py`; a genuine v1-shaped snapshot loads, tampering and unknown schema versions are rejected |
| Point-in-time guardrails (`available_at`, provenance) | **Verified** | `tests/unit/test_timestamp_provenance.py` (12); `SOURCE_DECLARED` is documented as "unverified," not "trustworthy" — see BUGS.md |
| Backtest / paper replay (`trader.paper`, `trader.orchestration.backtest`) | **Verified** | the whole M1–M4 test suite exercises this directly; the risk gate is independent of strategy code (`tests/security/test_boundaries.py`) |
| Experiment registration, Holm-adjusted multiplicity control (M4-04/M4-06) | **Verified** | `tests/unit/test_experiments.py`; sealed-family Holm step-down re-derived independently, not trusted from a stored row |
| Reproducibility / leakage / label-maturity / feature-provenance scanning (EL-030, EL-031) | **Verified** | `trader.orchestration.integrity`; re-run on every real trial this session, including the shadow eligibility path |
| Shadow runs (M5-02): isolation, advance/target persistence, idempotency, concurrency, crash recovery, independent verification | **Verified (mechanics); Blocked (acceptance)** | `tests/integration/test_shadow.py` (27 tests) exercises every mechanic for real. Acceptance is blocked because **no real register → backtest → evaluate_generation run in this codebase has ever produced a genuine `PASSED` verdict** — every real trial run through the real lifecycle (C-MECHANISM, C-POSITIVE-CONTROL, C-SELECTION, C-VOL) has reached `INCONCLUSIVE` or `REJECTED`. The mechanics tests therefore use a documented, test-only eligibility bypass (`_start_bypassing_eligibility`); the real public `shadow.start()`/`check_eligibility()` entry point still correctly refuses every one of those real verdicts. |
| Approval binding and promotion (M5-03, hardened) | **Verified (mechanics); Blocked (acceptance)** | `trader.promotion.approve()`, this pass. No longer trusts a stored `"passed"` string: it requires a closed, non-empty shadow run, independently re-derives the trial's eligibility via `shadow.check_eligibility()` against a fresh isolated rerun, independently re-verifies the shadow run's own recorded history via `shadow.verify()`, atomically rejects a duplicate or stale-champion approval inside its own write transaction, and binds the approval to the exact resolved `(run_id, shadow_run_id)` pair it came from. `tests/integration/test_promotion.py` (17 tests) exercise the real `approve()` entry point directly, including its honest, unmonkeypatched refusal of a real-but-ineligible trial (`test_approve_refuses_an_ineligible_trial_honestly`) — the correct outcome right now, not a gap. The other mechanics (duplicate/stale/human/empty/not-closed checks, and the write-phase binding itself) are exercised by monkeypatching only `shadow.check_eligibility`/`shadow.verify` inside the test file, never in `trader.promotion`, `trader.cli`, or `trader.api`. Blocked for acceptance for the same reason M5-02 is: there is no genuine `PASSED` trial to promote yet |
| Resolving a promotion back to a runnable, hash-verified strategy (`resolve_champion_strategy`) | **Verified** | New this pass (migration 0010 adds four resolved-run columns to `promotion_events`). Reads the exact `paper_runs` row a promotion pinned, re-derives that config's hash, and raises `Conflict` if it no longer matches — `test_resolve_champion_strategy_rejects_a_tampered_pinned_run` confirms real tamper detection, not a trusted stored hash. The very first promotion's "prior" (baseline) champion resolves to a real run too, never `null` — `test_rollback_restores_the_real_baseline_champion_not_null` |
| Activating a promoted champion in a new paper run (`activate_in_new_paper_run`) | **Verified** | New this pass, and deliberately separate from `approve()` — promotion binds evidence; activation is its own explicit human act, per invariant 5. Resolves the strategy, hash-verifies it, and starts one new, purely additive `PaperService` run. `test_activation_requires_its_own_separate_human_action` confirms no run exists until this is called and that a non-human caller is refused; `test_activation_leaves_every_existing_run_ledger_and_risk_state_untouched` confirms every existing `paper_runs`/`paper_ledger`/`risk_events` row is unchanged — activation never touches prior runs, ledgers, or risk limits |
| Rollback (M5-04, hardened) | **Verified (mechanics); Blocked (acceptance)**, same basis as M5-03 | `trader.promotion.rollback()`, this pass. Reverts the active champion to its prior value as one new append-only event, carrying forward the prior's own resolved-run pair so the reverted state is always resolvable to a real run — confirmed to leave the promotion it reverses byte-for-byte unchanged |
| Promotion is CLI-only, never a mutating API route | **Verified** | `tests/security/test_boundaries.py::test_promotion_cannot_reach_registry_or_the_risk_gate_directly_and_never_the_api` — both the import boundary and that `trader.api` never imports `trader.promotion`; unaffected by this pass's additions (`integrity`, `PaperService`, `Gates` are already-permitted imports at `promotion`'s layer) |
| "Current champion" actually changing what the engine runs next | **Partially built this pass, still gated by its own human act** | `current_champion_config_hash` remains a read model of the approval history. What changed this pass: `resolve_champion_strategy` and `activate_in_new_paper_run` now exist to turn an approved promotion into one real, running strategy — but only via that function's own separate, explicit human call (`promotion activate`), never automatically from `approve()`. Every other CLI/API command still loads its own configured strategy file, exactly as before |
| UI-06 (Approval Centre) | **Not started** | Blocked on M5-03 per TASKS.md; this pass stops before any UI work, per instruction. Next milestone |
| C-LEAK / C-CLONE / C-VOL / C-LUCKY demo candidates | **Verified, and correctly documented** | Real verdicts: C-LEAK rejected, C-CLONE inconclusive, C-VOL **rejected** on `max_turnover_ratio` (a rejection control), C-LUCKY blocked by `multiplicity_correction`. None of the four has ever reached `PASSED`. These are the honest, demonstrated outcomes of the real pipeline, not a gap to be closed |
| A genuinely eligible `PASSED` witness, end to end (register → backtest → evaluate → shadow → promote) | **Not demonstrated, and no further search for one is in scope for the research preview** | This remains the single gating fact behind every "Blocked (acceptance)" row above. `docs/C_SHADOW_CALIBRATION.md` records the bounded searches already run and why none has cleared the Holm floor; EL-043 explains why a single-trial generation needs an implausibly large effect to do so at all. Per the founder's explicit instruction for this pass, no further calibration search is being run to manufacture one — the honest rejection/inconclusive outcomes above, and the resulting blocked promotion, are themselves the demonstration the research preview reports |

## What this means for RP-1

RP-1's original acceptance criterion in an earlier draft of this document read "M5-03/M5-04/UI-06 plus
one genuine synthetic demo trial reaching `PASSED`." That is corrected here: **no further calibration
search is required for the v0.1 research preview.** The engine's job in this preview is to demonstrate
that the whole pipeline — register → backtest → evaluate → shadow → promote — honestly rejects what
should be rejected and honestly blocks promotion when no genuine evidence exists, not to manufacture a
`PASSED` verdict. That honest-refusal behavior is now fully implemented and verified end to end: M5-03
and M5-04 are hardened to independently re-derive eligibility and reproducibility rather than trust a
stored string, M5-02's shadow mechanics are unchanged and still correctly refuse every real trial run
through them, and the new `resolve_champion_strategy`/`activate_in_new_paper_run` functions show that
*if* a promotion were ever genuinely approved, the resulting strategy would resolve to a real,
hash-verified, tamper-checked run and activate in one new, isolated, purely additive paper run. ML
remains research-only throughout (see above); ML research is out of scope for promotion or activation
in this preview. The remaining work before RP-1 can be accepted is UI-06, explicitly deferred past
this pass. The next milestone is UI-06 and RP-2 — not another calibration cycle.
