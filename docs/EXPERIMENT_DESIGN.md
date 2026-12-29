# Experiment Design

## 1. Unit of comparison
Daily net portfolio return difference `d = r_challenger − r_champion` on aligned sessions. Pairing removes shared market movement.

## 2. Uncertainty
Circular block bootstrap on `d`: block length ≥ label horizon (5 sessions), also reported at 10 and 20; 10,000 resamples; **seed required**; one-sided lower bound.

## 3. How much can this detect?
Approximate minimum detectable annual improvement, one-sided 5% test with 80% power: `MDE ≈ 2.49 × σ_d / √T`, where `σ_d` is the annualised volatility of `d` and `T` is years out of sample. This is a normal approximation that ignores autocorrelation and multiple testing, so real values are worse.

| σ_d | 13 weeks | 1 year | 3 years | 5 years |
|---|---|---|---|---|
| 2% | 9.9% | 5.0% | 2.9% | 2.2% |
| 4% | 19.9% | 9.9% | 5.7% | 4.4% |
| 8% | 39.8% | 19.9% | 11.5% | 8.9% |

Consequences: most realistic small improvements will be INCONCLUSIVE; similar strategies (small `σ_d`) are easier to separate; a 13-week shadow run cannot establish significance. The registration screen shows the MDE before the user spends a test window.

Reproduced by `scripts/power_analysis.py`; dependence, multiple testing and gate pass rates are in [EVALUATION_GATES_PROPOSAL](EVALUATION_GATES_PROPOSAL.md).

## 4. Stress and stability
Costs ×2 and slippage 25 bps; 1-session execution delay; open-gap shocks; remove best 5 sessions; regime splits (trend on/off, volatility terciles); parameter neighbours ±20%.

## 5. Demo suite (synthetic, seeded)
Planted failure modes: momentum crash regime, 2:1 split, dividend, missing open, halt, delisting, stale file, late-arriving record, opening gap.

| Candidate | Change | Expected verdict |
|---|---|---|
| Champion | `momentum-trend-v1` | — |
| C-LEAK | Uses a value before its `available_at` | REJECTED at integrity |
| C-CLONE | Identical to champion | INCONCLUSIVE |
| C-LUCKY | Best of many random variants on development | REJECTED or INCONCLUSIVE |
| C-VOL | Volatility-aware regime filter targeting the planted crash, effect planted large enough to detect | REJECTED on `max_turnover_ratio` — a rejection control demonstrating the turnover guardrail, not a passing candidate (see BUGS.md EL-034) |

A separate, clearly-labeled demo trial, constructed to actually clear every gate, is what demonstrates PASSED → shadow → eligible for approval; C-VOL's own real verdict is REJECTED and must never be presented otherwise.

The shadow step in the demo replays held-back synthetic data and is labelled **SIMULATED SHADOW**. It can never be recorded as forward evidence. This demonstrates mechanics, not market performance.
