# EdgeLoop — Product Requirements

Status: **M2 and M3 built; M4 (synthetic-only self-improving research and validation loop) built and verified this session, awaiting founder acceptance — see [SESSION_HANDOFF.md](SESSION_HANDOFF.md)** · Date: 2026-12-23 · Tagline: *Trade. Learn. Validate. Evolve.*

## 1. Problem
Rule-based trading bots repeat one strategy until a developer edits it. They do not separate bad decisions from bad luck, notice that market conditions changed, or show objectively that a replacement is better. Developers then "improve" a strategy by rerunning backtests until one looks good, which mostly finds noise.

## 2. Solution
A local-first research and paper-trading system with two separated loops. The **trading loop** applies one frozen, approved strategy under an independent risk gate and journals every decision, including rejections. The **learning loop** reviews matured outcomes, proposes bounded changes, tests them under a protocol frozen before evaluation, shadows survivors forward in time, and adopts nothing without human approval. "Keep the champion" and "insufficient evidence" are successful outcomes.

## 3. Objective
Make it cheap to propose a change and hard to adopt one that has not earned it.

## 4. Personas and user stories
| Persona | Story |
|---|---|
| P1 Individual quant researcher | As P1, I import permitted data, run a baseline and see every decision and reason, so I can tell what drove results. |
| P1 | As P1, I register a challenger and get PASS / REJECTED / INCONCLUSIVE with the gates that decided it. |
| P2 Experienced systematic trader | As P2, I see why a name was BLOCKED or HELD, and pause or halt paper activity at once. |
| P2 | As P2, I approve a paper promotion against exact hashes and can roll back. |
| P3 Developer | As P3, I add a data provider or strategy without touching the risk gate or validator, and reproduce any run from its manifest. |

## 5. Requirements
| ID | Module | Requirement | Acceptance criterion | Milestone |
|---|---|---|---|---|
| PR-01 | Market Scout | Dated eligible universe; trend, momentum, volatility, liquidity, regime features | Rerun gives identical universe with a reason per exclusion | M1 |
| PR-02 | Signal Engine | Ranked BUY/REDUCE/EXIT/HOLD/BLOCKED with uncertainty and explanation; run-level NO TRADE | Every eligible and held instrument has one action and reason code | M1, M3 |
| PR-03 | Risk Manager | Independent cash, exposure, concentration, liquidity, drawdown, freshness checks | Property tests find no order path that skips the gate | M2 |
| PR-04 | Paper Execution | Order lifecycle, partial fills, rejections, cancels, fees, slippage, missing prices | Hand-calculated fixture matches to the paisa | M2 |
| PR-05 | Trade Journal | Decisions, versions, observations, fills, outcomes, rejected opportunities | Any fill traces to signal, policy, data snapshot and code commit | M2 |
| PR-05b | Learning and registry | Point-in-time labels, chronological/purged/embargoed splits, no-skill/rule-based/ridge/LightGBM-quantile forecasts, append-only model registry; research-only, cannot reach order execution, risk policy or active strategies | Boundary tests forbid `learning`/`registry` importing `risk`, `execution`, `paper`, `orchestration`, `signals`, `scout`; registry never deserializes pickled/executable artifacts | M3 |
| PR-06 | Critic | Review each eligible closed trade and the opportunity set; recurring error categories | A winning rule-breaking trade is flagged; no rule from one trade | M4 (built) |
| PR-07 | Strategy Researcher | Bounded, versioned hypotheses and candidates | Out-of-bounds or risk-limit edits are rejected | M4 (built; EL-027 caught a real bypass) |
| PR-08 | Independent Validator | Reproduce and accept/reject under a pre-registered protocol | Planted leaky candidate REJECTED; clone INCONCLUSIVE | M4 (built against a synthetic test fixture; real D-08 gates not activated) |
| PR-09 | Approval Centre | Compare, approve/reject with reason, stage, keep rollback history | Changed artifact invalidates approval | M5 |
| PR-10 | Graphical terminal | Browser dashboard with clear source and state labels | Full loop completes without a terminal after launch | M2 shell → M6 |
| PR-11 | CLI and launcher | One-command start; typed commands over the same services | CLI and API give identical results for one spec | M2, M6 |
| PR-12 | Local jobs | Progress, failure, cancel, run IDs, restore after reopen | Kill backend mid-job: restart shows a consistent state | M2, M6 |

Traceability to tests is in [TEST_PLAN.md](TEST_PLAN.md) §3.

## 6. Scope
**v1:** Indian listed cash equities, INR, long-only, unlevered, daily bars, daily scouting, weekly portfolio review (configurable), historical research and paper trading, macOS on Apple Silicon first, one local user.

**Non-goals:** live or broker orders; order-capable credentials; crypto, derivatives, leverage, shorting, intraday; hosted or multi-user service; public signals; desktop packaging; LLM price prediction or LLM-placed orders; any promise of returns.

## 7. Success metrics (about the software, not returns)
- Same manifest → same decisions and ledger (money exact; floats within 1e-9).
- Zero risk-gate bypasses in property and adversarial tests.
- 100% of fills traceable to decision, data, code and policy.
- All planted invalid candidates rejected in the demo suite.
- A first-time user completes the synthetic demo unaided and can explain one HOLD from the trace.

## 8. Dependencies and constraints
Python 3.12, uv, Node LTS; permitted data for anything beyond synthetic ([DATA_RIGHTS.md](DATA_RIGHTS.md)); founder decisions in [DECISIONS.md](DECISIONS.md). No paid service is required through M3.

## 9. Risk register
L = likelihood, I = impact (H/M/L). These are anticipated risks; observed defects are in [BUGS.md](../BUGS.md).

| ID | Risk | L | I | Mitigation |
|---|---|---|---|---|
| R-01 | Too little data to tell a challenger from noise | H | H | State minimum detectable effect before running; INCONCLUSIVE is normal ([EXPERIMENT_DESIGN.md](EXPERIMENT_DESIGN.md) §3) |
| R-02 | Survivorship bias from a current-listings universe | H | H | Point-in-time membership or label results "restricted universe" |
| R-03 | Data terms forbid an intended use or change | M | H | Deny-by-default rights engine; synthetic fallback; re-check dates |
| R-04 | Look-ahead leakage | M | H | `available_at` everywhere; mutation tests; leakage gate |
| R-05 | Holdout reused until it becomes training data | H | H | Holdout registry; one-shot evaluation; forward data for later generations |
| R-06 | Corporate actions corrupt returns or holdings | M | H | Raw-price fills plus ledger actions; split/dividend tests (see BUG-003) |
| R-07 | Cost model wrong or outdated | M | M | Dated, sourced fee schedule; stress scenarios |
| R-08 | Local "sealed" data readable by the same OS user | H | M | Documented limit; process separation and access log ([THREAT_MODEL.md](THREAT_MODEL.md)) |
| R-09 | Cloud sync evicts files or copies restricted data off-device | H | H | Data directory outside synced folders (decision D-02) |
| R-10 | Scope too large for a solo builder | M | H | Gate each milestone; UI grows with real contracts |
