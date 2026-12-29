# Implementation Plan

No dates. Effort is a rough judgment in focused person-weeks for one or two experienced developers; it is not based on measured velocity. Task details and acceptance tests are in [TASKS.md](../TASKS.md). Test commands are the intended ones and **do not exist yet**.

| M | Outputs | Tasks | Test command | Entry → Exit | Data / licence | Cash cost | Effort | Rollback |
|---|---|---|---|---|---|---|---|---|
| M0 | Specs, backlog, decisions | M0-01…04 | review | Brief → founder approves decisions | none | 0 | this session + review | delete drafts |
| M1 | Scaffold, providers, synthetic data, rights gate, features, calendar, baseline | M1-01…04, DATA-01…06 | `uv run pytest tests/unit tests/security` | Approval → offline deterministic baseline; rights and leakage tests pass | synthetic; DATA-04/05 optional | 0 | 2–3 | git revert; data dir disposable |
| M2 | Risk gate, orders, ledger, corporate actions, journal, replay, recovery, CLI, read-only UI shell | M2-01…07, UI-01…02 | `uv run pytest tests/property tests/replay` | M1 → hand-worked fixture matches; crash test passes; independent accounting review | synthetic | 0 | 3–4 | migration down via restore |
| M3 | Ridge and LightGBM, splits, calibration, model registry | M3-01…04 | `uv run pytest tests/unit tests/regression` | M2 accounting signed off → reproducible walk-forward | synthetic | 0 | 2–3 | champion stays rule-based |
| M4 | Critic, Researcher, Validator, trial history; optional Claude | M4-01…06, UI-03…05 | `uv run pytest tests/integration` | M3 → demo verdicts as expected | synthetic; Claude needs rights + budget | 0; API metered if enabled (price to verify) | 3–4 | disable learning loop; trading loop unaffected |
| M5 | Sealed evaluation, shadow, approval binding, promotion, rollback | M5-01…04, UI-06 | `uv run pytest -k "approval or rollback or shadow"` | M4 → stale approval and crash-during-activation tests pass | synthetic | 0 | 2–3 | roll back to previous champion |
| M6 | Full UI, onboarding, launcher, backup, security, packaging | M6-01…05, UI-07…10 | `uv run pytest && npm --prefix frontend test && npm --prefix frontend run e2e` | M5 → M6 acceptance in browser; restore verified | licence review | 0 | 4–6 | previous tag |
| M7 | Desktop wrapper evaluation | — | — | **Not approved** | — | — | — | — |

Total M1–M6: about 16–23 person-weeks. Largest uncertainties: corporate actions and point-in-time data, validator statistics, UI scope, and whether real data can support meaningful tests at all.

The graphical shell starts in M2 and gains real screens as each service contract lands.

## First demo
`edgeloop start` → "Run demo" → seed fixed → baseline run across the planted failure modes → open a HOLD and a BLOCKED → Critic groups the momentum-crash losses → evaluate C-LEAK (rejected), C-CLONE (inconclusive), C-VOL (rejected on `max_turnover_ratio` — a rejection control, not a passing candidate; see BUGS.md EL-034) → a separate, clearly-labeled demo trial reaches PASSED → simulated shadow → approve → activate → roll back → audit trail. See [EXPERIMENT_DESIGN.md](EXPERIMENT_DESIGN.md) §5.
