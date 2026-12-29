# M1 acceptance report (2026-12-23)

Founder status: **conditionally accepted** as a foundation. Scope: synthetic data only.

## Verdict by requirement
| Requirement | Verdict | Evidence |
|---|---|---|
| Legacy regression fixes independently inspected | **PASS** after fixes | A separate reviewer agent (same model family, not a human) probed a fixed clone at `b3ba76a`: no Critical or High defect, ten findings. Fixed: EL-009…EL-015. Open and recorded: EL-016, EL-017 |
| Corporate actions | PASS | `tests/regression/`, `test_replay_actions.py` |
| Portfolio valuation | PASS | P&L identity exact in paise (`test_pnl_identity.py`) |
| Look-ahead prevention | PASS | Future-mutation and truncation tests; fills sized from prior sessions' volume |
| Transaction charges: versioned fixtures | PASS | `tests/fixtures/charges-v2.json`, computed by hand |
| Transaction charges: accuracy | **BLOCKED** | No genuine contract note. `FEE_ACCURACY = "unverified"`; non-synthetic simulation is refused |
| Clean build from lockfiles | PASS | Fresh clone: `uv sync --frozen`, ruff, mypy, 116 tests, reproducibility; `npm ci --ignore-scripts`, 3 tests, build |
| CI workflow | **BLOCKED** (written, never run) | `.github/workflows/ci.yml`; there is no remote and nothing was pushed |
| Apache-2.0 prepared | PASS, pending your confirmation | `LICENSE`, `NOTICE`. No EdgeCore code copied. Runtime dependencies are MIT/BSD/Apache; MPL appears only in development tools |
| Coverage and cost report | PASS | [DATA_COVERAGE_COST](DATA_COVERAGE_COST.md); adjustment and delisting behaviour marked unverified |

## Charge rules: what is verified
| Rule | Status |
|---|---|
| STT 0.1% buy and sell; value and tax round to the nearest rupee | Verified: NSE levies page; STT Rules 2004 rule 4 |
| Stamp 0.015% on delivery buys | Rate verified (SEBI FAQ). Per-trade rounding unverified |
| Exchange, IPFT, SEBI rates and effective dates | Verified against NSE pages and circular NSE/FA/73061 |
| GST 18% base; paisa rounding; DP charges; contract-note aggregation | **Unverified** |

No material failure remains open for synthetic research, so M2 proceeds.
