# Risk Policy

Implemented in `src/trader/risk/` (M2). Files under `configs/risk/`:

| File | Use |
|---|---|
| `synthetic-test-v1.yaml` | Original restrictive test values. Kept unchanged for reproducibility |
| `synthetic-test-v2.yaml` | D-09, founder-approved 2026-12-23 for synthetic simulation only. Same cap as v1, tighter gross/cash, and a separate `target_position_pct` |
| `paper-v1.proposed.yaml` | [Proposal](RISK_POLICY_PROPOSAL.md) for **real-data** use. Still open; refused until a human fills `approved_by` |

A run stores a full copy and hash of its policy. Editing a file never changes an existing run. No
service, API route, CLI command, strategy or candidate can change a limit.

## Target vs. cap (ADR-022)
`target_position_pct` is the normal, intended per-name weight a strategy should aim for. It is carried
on the policy file for visibility next to the cap it is paired with, but the gate below never reads it,
so it can never be the thing that actually limits an order — only `max_position_pct` does that. Leverage
and short selling are prohibited structurally, not by a policy field: the ledger (`portfolio/ledger.py`)
raises if an entry would make cash or a holding negative.

## Limits
| Limit | v1 (test) | v2 (D-09, synthetic only) | On breach at order time |
|---|---|---|---|
| Target position, % NAV (informational) | – | 8 | not enforced; see above |
| Position, % NAV | 10 | 10 | Clip, else reject `POSITION_CAP` |
| Sector | 25 | 25 | `SECTOR_CAP` (unknown sectors share one bucket) |
| Gross exposure | 95 | 90 | `GROSS_CAP` |
| Cash floor | 5 | 10 | `CASH_FLOOR` |
| Order vs 20-session median traded value | 2 | 2 | `ADV_CLIP` |
| Fill vs 20-session median volume | 10 | 10 | Partial fill |
| Cost and gap buffer | 1 | 1 | Reserved before sizing |
| Open above decision close | 8 | 8 | Buy cancelled `GAP_LIMIT` |
| Daily loss, close NAV | 2 | 2 | `RISK_REVIEW` |
| Drawdown from peak, close NAV | 10 | 10 | `HALTED` |
| Order life | 3 sessions | 3 sessions | `EXPIRED` |

Buys are sized against the projected book (holdings, plus open buys, minus open sells, less cash and
charges reserved for open buys) and checked again at the actual fill price against the actual book.
Missing price or liquidity, an ineligible name, or a stale holding rejects the buy (fails closed).

The paired strategy baseline is versioned the same way: `configs/strategies/momentum-trend-v1.yaml`
(target 10%, unchanged) and `momentum-trend-v2.yaml` (target 8%, paired with `synthetic-test-v2.yaml`).
`edgeloop paper create` takes `--strategy` and `--policy` to pick either pair; both CLI commands and the
API default to v1 when neither is given, so nothing that already ran is affected.

## States
```mermaid
stateDiagram-v2
  RUNNING --> PAUSED: human pause
  PAUSED --> RUNNING: human resume
  RUNNING --> RISK_REVIEW: daily loss, held name suspended
  RISK_REVIEW --> RUNNING: human resume
  RUNNING --> HALTED: drawdown, human halt
  PAUSED --> HALTED
  RISK_REVIEW --> HALTED
  HALTED --> RISK_REVIEW: human reset with reason
```
- The state belongs to the account, not to a run: a new run cannot escape a halt.
- Code can only make the state stricter. Relaxing it needs an actor named `human:` and a reason.
- It is an append-only event log, read at every step, so a restart never re-enables trading.
- Every breach is recorded, even if the state is already stricter.
- The drawdown peak restarts only for a run that itself breached drawdown and was then reset and resumed,
  and that is recorded as a `REBASELINE` event. A manual halt and reset, or a daily-loss review, restarts
  nothing.

## Risk reduction while restricted
Only sells, never more than held minus already committed. In `RISK_REVIEW` and `HALTED` new exits wait in
`SUBMITTED` for a human to confirm, and sells already accepted return to `SUBMITTED`. A halt does not
guarantee an exit: a suspended name or missing open simply does not fill.

## Known limits
- Caps apply when an order is made and filled. A breach from price drift is not force-sold and is not
  separately journalled; further buys in that bucket are clipped or rejected.
- No volatility budget or covariance limit (was in the M0 draft).
- "Human" means whoever holds the local session token or runs the CLI. There is no user authentication.
