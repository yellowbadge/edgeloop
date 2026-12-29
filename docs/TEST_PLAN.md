# Test Plan

**Status (M2):** unit, property, integration, regression, security and frontend component tests exist;
results are in [M2_REPORT](M2_REPORT.md). Not yet: Playwright end-to-end, accessibility, screenshots,
dependency vulnerability audit for Python, backup/restore. The default run uses synthetic data only.

## 1. Layers
unit, integration, property (Hypothesis), replay, regression, security/adversarial, frontend component, accessibility, end-to-end.

## 2. Required cases
| Group | Cases |
|---|---|
| Leakage | future bar mutation leaves past decisions unchanged; availability, membership, actions, transforms, matured labels |
| Providers | mocked partial, empty, error, unexpected schema, expiry, 429, duplicates, stale, timezone, switching |
| Rights | NSE blocked from features, learning, validation, simulation; restricted export and Claude calls blocked; lineage intersection |
| Token | allow-list has no order endpoint; redaction; no network unless enabled |
| Execution | no same-close fill, missing open, halt, gap, partial, costs, sells-before-buys |
| Accounting | conservation, P&L, rounding, fees, split, dividend, delisting, dedupe, restart |
| Risk | every cap, halts, staleness, concurrent orders, infeasible allocation, unauthorised reset |
| Critic | winning bad decision, losing good decision, rejected signals, immature outcomes |
| Validation | leaky/lucky rejected, clone inconclusive, frozen protocol immutable |
| Reproducibility | same manifest → same results within tolerance |
| LLM | malformed output, injection, unavailable, budget exhausted, no escalation |
| Approval | stale, duplicate click, non-human actor, crash during activation, rollback keeps ledger |
| Platform | localhost-only, Host/Origin/CSRF, secret scan, dependency audit, migrations, real restore |
| UI | routes, responsive, chart ranges, loading/error/stale/empty/failed, paper labels, cancel, keyboard, contrast, screenshots |

## 3. Requirements-to-tests matrix
Corrected 2026-12-23: this used to list planned test paths that were never created; it now names the
actual files, or says plainly that nothing exists yet.

| Requirement | Actual coverage |
|---|---|
| PR-01 point-in-time features | `security/test_rights_and_safety.py`, `integration/test_replay.py::test_changing_the_future_cannot_change_the_past` |
| PR-02 signals/baseline | `integration/test_replay.py` |
| PR-03 risk gate independence | `unit/test_risk.py`, `security/test_boundaries.py::test_the_risk_gate_is_independent_of_strategy_code` |
| PR-04 execution / hand-worked fixture | `regression/test_edgecore_defects.py` (BUG-003 split fixture), `unit/test_accounting.py` |
| PR-05 traceability | `integration/test_paper.py::test_trace_links_decision_to_fill_fee_and_outcome` |
| PR-06 critic | Not built. M4 |
| PR-07 researcher bounds | Not built. M4 |
| PR-08 validation / demo verdicts | Gate, bootstrap and Holm helpers exist (`unit/test_validation_and_gates.py`); no critic, researcher or demo verdicts. M4 |
| PR-09 approval / rollback | Strategy rollback within a run exists (`integration/test_paper.py::test_strategy_change_and_rollback_keep_history`); promotion approval does not exist. M5 |
| PR-10 UI / e2e | `frontend/*` component tests exist and build is checked; no Playwright, accessibility or screenshot tests. M6 |
| PR-11 CLI/API parity | Service-level parity only; the CLI itself has no test invoking it directly. See BUGS EL-024 |
| PR-12 job recovery | `integration/test_paper.py::test_crash_mid_step_leaves_no_trace_and_resume_matches_uninterrupted`, `test_concurrent_advances_never_duplicate` |

## 4. Reporting
Each milestone records exact commands, PASS/FAIL/SKIP counts and evidence. "Passed" is written only for a command that ran.

## 5. Acceptance strategy
Integrity tests are release blockers. Accounting needs a hand-worked fixture plus review by someone who did not write it. Every defect gets a regression test before it closes.
