# M2 report (2026-12-23)

## Founder decision
**M2 accepted on 2026-12-23 for synthetic simulation.** This does not approve the paper risk policy, the
evaluation protocol, real data or M3.

## Recommendation
**Accept M2 for synthetic simulation, with the limits below. Do not start M3 until you have reviewed it.**
It is not ready for real data or for judging a strategy.

## Built
| Area | Where |
|---|---|
| Risk gate, states, policy | `src/trader/risk/`, `configs/risk/` |
| Session engine, order lifecycle, journal | `src/trader/paper/` |
| Services and read models | `orchestration/paper.py`, `paper_views.py` |
| Migration 0002 (append-only) | `db/migrations/versions/0002_paper.py` |
| API with session protection; CLI | `api/`, `cli/` |
| Command Centre, Market Scout, Portfolio & Risk, Trade Journal | `frontend/src/` |
| Evaluation protocol | [EVALUATION_PROTOCOL](EVALUATION_PROTOCOL.md) |

## Checks run
From a fresh clone of commit `8686a72`, using only the lockfiles:

| Command | Result |
|---|---|
| `uv sync --frozen` | ok |
| `uv run ruff check .` / `uv run mypy` | clean / no issues, 56 files |
| `uv run pytest` | 162 passed (unit 58, property 4, integration 44, regression 21, security 35); 1 deprecation warning; 0 skipped |
| `uv run python scripts/reproducibility_check.py` | snapshot, replay, run id and paper fingerprint identical across two empty stores |
| `npm --prefix frontend ci --ignore-scripts` | 0 vulnerabilities reported |
| `npm --prefix frontend test` / `run build` | 5 passed / built |

Against a running local backend, in the built-in browser: advance, scout, portfolio, halt, reset,
resume, journal search, a decision trace, confirm one exit and cancel another. The confirmed one filled;
no console errors. These were manual clicks, not an automated end-to-end suite.

**Skipped or not done:** CI has never run (no remote); Playwright, accessibility and narrow-screen checks;
Python dependency vulnerability audit; a hard `kill -9` test (crashes were injected as exceptions);
large datasets; any real data.

## Sample reconciliation (synthetic, run `3bfb1da3…`, as of 2026-09-30, all 248 sessions)
| Book | ₹ | Profit and loss | ₹ |
|---|---|---|---|
| Cash | 3,09,804.23 | Opening capital | 10,00,000.00 |
| Receivable | 0.00 | + realised | 27,152.65 |
| Holdings at close | 7,30,383.51 | + unrealised | 19,517.47 |
| | | + dividends | 0.00 |
| | | − charges | 6,482.38 |
| **NAV** | **10,40,187.74** | **Total** | **10,40,187.74** |

248 sessions checked, 0 mismatches; 6,178 shares filled in order events and 6,178 in the ledger.
89 fills, 89 charge entries, 1 bonus issue. 819 decisions: 67 approved, 20 clipped, 22 rejected, 710 with
no order. This run held no name on its dividend or split date, so those paths are shown by tests, not here.
The NAV figure is made-up data and says nothing about performance.

## Independent review
Two separate reviewer agents (same model family as the author; **not** a human audit) probed fixed clones.

| Review | Found | Outcome |
|---|---|---|
| M1, commit `b3ba76a` | 0 critical/high; 10 medium/low | 7 fixed (EL-009…015); gaps in feature lookbacks and valuation of long suspensions recorded (EL-016, 017) |
| M2, commit `33d1af0` | 1 high, 2 medium, 2 low | All 5 fixed with tests (EL-018…022) |

The high finding: a manual halt, reset and resume restarted the drawdown peak, so the drawdown halt could
be dodged. **The fixes to the M2 findings have not been independently re-reviewed.**

The M2 reviewer also checked, and found sound: caps over five seeds at two capital sizes (position ≤ 10%,
gross ≤ 90.9%, cash ≥ 9.1%); crash-and-retry determinism; token, host and origin refusals.

## Known limitations
- Synthetic, simulated feed: a paper run is not forward evidence.
- Charges unverified against a contract note; imported data cannot be simulated (EL-005).
- Price drift can leave a position or sector above its cap (seen: 11% against 10%); buys are then clipped,
  nothing is force-sold, and no event is written (EL-025).
- "Human" means holder of the session token or CLI user (EL-026).
- Advance is synchronous; strategy rollback is service-only (EL-024); job status after a hard kill (EL-023).
- No benchmark series, volatility budget, confidence scores or official trading calendar.
- UI types are hand-written; drift from the API is not checked.

## Blockers for M3, in order
1. **Your review of M2** and a decision on [the paper risk policy](RISK_POLICY_PROPOSAL.md).
2. **A permitted data source** with verified adjustment, delisted names, point-in-time membership and
   announcement-dated corporate actions. About six years are needed for the gates to be evaluable.
   ([coverage](DATA_COVERAGE_COST.md))
3. **Approval of the [evaluation protocol](EVALUATION_PROTOCOL.md).**
4. Feature lookbacks aligned to sessions (EL-016) before any labels or models are built on them.
5. A contract note, or written rounding rules, before non-synthetic simulation.
6. Push to a private remote (your choice) so CI actually runs.
