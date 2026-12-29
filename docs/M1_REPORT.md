# M1 report (2026-12-23)

## Verdict
**M1 foundation: met on synthetic data, ready for your review.** Not independently reviewed. Still open: CI, LICENSE (D-11), dataset coverage and cost report (DATA-06).

## Implemented (`src/trader/`)
| Area | Modules |
|---|---|
| Types, errors, storage safety | `domain.py`, `errors.py`, `config.py` |
| Data | `data/synthetic.py`, `providers.py`, `rights.py`, `validation.py`, `snapshot.py`, `universe.py` |
| Database and audit | `db/`, `journal/audit.py` |
| Accounting | `portfolio/ledger.py`, `corporate.py`, `execution/costs.py`, `simulator.py` |
| Research | `features/build.py`, `scout/eligibility.py`, `signals/baseline.py`, `orchestration/replay.py` |
| Gates | `validation/gates.py`, `bootstrap.py` |
| Interfaces | `orchestration/services.py`, `cli/main.py`, `api/app.py`, `frontend/` |

## Checks run
| Command | Outcome |
|---|---|
| `uv run pytest` | 64 passed: unit 27, property 2, integration 20, regression 4, security 11; 1 deprecation warning |
| `uv run ruff check .` / `ruff format --check .` | clean |
| `uv run mypy` (strict) | no issues, 42 files |
| `npm --prefix frontend test` | 3 passed |
| `npm --prefix frontend run build` | built |
| Clean copy: `uv sync --frozen`, `npm ci`, tests, build, demo | 64 passed; frontend 3 passed; same result hash |
| Browser against the live server | records shown, no console errors; POST returned 405 |

| Required property | Evidence |
|---|---|
| Conservation and split invariance | `tests/property/`, `test_bug_003_*`, `test_replay_actions.py` |
| No future leakage | `test_changing_the_future_cannot_change_the_past` |
| Earliest execution and missing data | `test_every_fill_is_after_its_decision`, `test_no_fill_without_a_tradable_open` |
| Reproducibility | `test_generator_and_replay_are_deterministic`, snapshot round trip |
| Unauthorised data refused | `tests/security/test_rights_and_safety.py` |
| Migration integrity | up, down, up; columns match the models |
| No broker endpoints or credentials | GET-only route test and source scan |

Not tested: kill-and-restart, concurrency, large datasets, real data, end-to-end browser automation, vulnerability scan of Python packages.

## Defects
EdgeCore BUG-001…004 fixed and covered; BUG-005 avoided. EL-001…004 found and fixed. Outstanding EL-005…008: see [BUGS](../BUGS.md).

## Reuse
No EdgeCore code copied: see [REUSE_MATRIX](REUSE_MATRIX.md).

## Gates awaiting approval
[EVALUATION_GATES_PROPOSAL](EVALUATION_GATES_PROPOSAL.md).

## Demonstration
See the README. The demo buys and sells the baseline on made-up prices. Its NAV figure says nothing about markets. It happens to hold a name through the bonus issue only; the split, dividend and delisting paths are proven by tests.

## Blockers for M2
1. Your acceptance of M1.
2. D-09: approve risk limits before the risk gate is built.
3. M2-04: a real contract note or official rounding rules to verify charges.
4. Before any real data: D-04, D-05. Before any evaluation: D-08.
