# Algorithms

Status: Draft (M0); M2 implements the baseline and sizing caps of §1–§4 without a volatility budget, and fill liquidity uses the prior 20 sessions' median volume. Parameters are **research defaults for synthetic testing**, not recommendations.

Notation: `t` is the decision session; `C` adjusted close, `O` open, `V` volume. All inputs satisfy `available_at <= cutoff(t)`.

## 1. Eligibility (Scout)
Member of the universe at `t`; listed, not suspended; ≥ 252 valid sessions; close ≥ ₹20; `ADV20 = median(raw_close × V, 20) ≥ ₹5 crore`; no missing bar in the last 5 sessions. Each failure records a reason code.

## 2. Features
| Name | Formula | Warm-up |
|---|---|---|
| `mom_126_5` | `C[t-5]/C[t-126] − 1` | 127 |
| `ret_5`, `ret_20` | `C[t]/C[t-n] − 1` | n+1 |
| `trend_100` | `C[t]/SMA(C,100) − 1` | 100 |
| `vol_60` | `stdev(daily returns,60) × √252` | 61 |
| `dd_126` | `C[t]/max(C,126) − 1` | 126 |
| `adv_ratio` | `ADV5/ADV60` | 60 |
| `regime_on` | equal-weight eligible index above its 100-session mean | 100 |

Missing values stay missing; nothing is filled with zero.

## 3. Baseline strategy `momentum-trend-v1`
1. Candidates: eligible, `trend_100 > 0`, `vol_60 ≤ 0.60`.
2. Rank by `mom_126_5` descending, ties by `instrument_id`.
3. Enter from the top until 10 names are held; keep a holding while rank ≤ 20 and filters pass (hysteresis cuts turnover).
4. Target weight = `min(1/10, caps)`; unused weight stays cash.
5. If `regime_on` is false: no new buys or increases; exits still apply.

Actions: BUY (new or increase), REDUCE, EXIT, HOLD, BLOCKED (data, tradability or risk). NO TRADE is a run-level result.

Comparators: cash; equal-weight eligible universe (same costs); benchmark total-return index only if licensed and available, otherwise shown as unavailable.

## 4. Sizing and risk order
Target value = weight × NAV; shares = floor(value / cutoff close), reserving a cost-and-gap buffer of 1%. The gate checks, in this order: system state → data freshness → instrument tradability → cash → position cap → sector cap → gross exposure → ADV participation → volatility budget → loss/drawdown state. Sells are processed before buys.

## 5. Supervised models (M3)
- Label: `y = O[t+6]/O[t+1] − 1` minus the equal-weight eligible return over the same interval. Matured only once `O[t+6]` is available.
- Models: ridge first; LightGBM quantile (q10, q50, q90) second; quantile crossing sorted and counted.
- Splits: chronological expanding walk-forward; purge labels overlapping the evaluation window; embargo ≥ 5 sessions; scalers and calibrators fitted inside the training window only.
- Calibration: coverage of q10–q90 by regime on a calibration window.
- Report predictive skill (rank IC, pinball loss, coverage) **separately** from net portfolio performance. A better forecast is not by itself a better strategy.

## 6. Decision threshold
Act only if `expected_benefit − estimated_cost > h`.
- Fixed: `h = h0` (0.25%).
- Adaptive: `h = h0 + clip(k × MAE_60matured, 0.001, 0.01)`, `k = 1.5`; needs ≥ 20 matured errors, else fixed, tagged `WARMUP`.
- The adaptive rule is judged against a fixed `h` tuned on development data to **match its turnover**, so it cannot win merely by trading less.
`h0` and `k` are inherited from EdgeCore and are unvalidated.

## 7. Regime filters
Start with `regime_on` and a volatility-tercile filter. Change-point or HMM models need a registered experiment showing the simple filter is insufficient.

## 8. Research augmentation
Allowed moves: parameter search inside declared bounds, feature ablation, stability checks, challenger models. One or two changes per candidate. Every trial is recorded. Ensembles, online learning, bandits and RL are out of v1; RL only ever offline.
