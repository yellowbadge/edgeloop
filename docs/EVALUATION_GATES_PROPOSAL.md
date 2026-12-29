# Evaluation gates: proposal for approval (2026-12-23)

Status: **adopted as provisional design defaults on 2026-12-23; not active.** The values are now in `evaluation_gates.yaml` with no `approved_by`. Binding definitions are in [EVALUATION_PROTOCOL](EVALUATION_PROTOCOL.md); this page keeps the reasoning.

Numbers below come from `uv run python scripts/power_analysis.py` (simulation, seed 20261223): Gaussian AR(1) daily paired differences, tracking volatility σ_d, one-sided circular block bootstrap (block 5).

## Proposed values

| Field | Unit | Proposed | Conservative | Less restrictive |
|---|---|---|---|---|
| `evidence.min_oos_years` | years out of sample | **3** | 5 | 2 |
| `evidence.min_matured_decisions` | weekly decisions with a complete label | **150** | 250 | 100 |
| `guardrails.max_drawdown_worsening_pp` | percentage points of maximum drawdown, challenger minus champion | **2.0** | 1.0 | 3.0 |
| `guardrails.max_turnover_ratio` | challenger / champion annual turnover | **1.00** | 0.90 | 1.25 with a turnover-matched comparator |
| `guardrails.min_stressed_excess_return_pct` | annualised %, net, 15 bps slippage | **0.0** | 1.0 | −1.0 |
| `improvement.one_sided_confidence` | probability, Holm-adjusted across declared trials | **0.95** | 0.975 | 0.90 |
| `improvement.materiality_margin_pct` | annualised net excess % the lower bound must clear | **0.0** | 1.0 | 0.0 (none lower is meaningful) |
| `improvement.min_point_estimate_pct` | annualised net excess %, point estimate | **2.0** | 3.0 | 1.0 |

## Why, and what it costs

| Field | Why | Trade-off | Effect on sample size and INCONCLUSIVE |
|---|---|---|---|
| `min_oos_years` | 3 years spans more than one regime while leaving history for training | Shorter admits one-regime luck; longer exhausts usable history | 2 y needs a 7.0% edge (σ_d 4%) for 80% power, 3 y 5.7%, 5 y 4.4%. Under 3 y is always INCONCLUSIVE |
| `min_matured_decisions` | About 3 years of weekly reviews; counts decisions, not overlapping daily labels | Strategies that rarely act mature slowly | Above ~156 per 3 years, it forces a longer window |
| `max_drawdown_worsening_pp` | Matches the earlier blueprint draft. 1 pp looks strict but mostly rejects on noise | Accepts slightly deeper drawdowns. The 10% halt in the risk policy stays independent of this | At σ_d 4%, a challenger with no worse true risk is rejected 33% of the time at 1 pp, 19% at 2 pp, 11% at 3 pp. This gate REJECTS rather than returns INCONCLUSIVE |
| `max_turnover_ratio` | "Better because it trades more" is not accepted | Rejects improvements that need more trading even when they pay their costs | Turnover is measured, not estimated, so it adds no statistical noise |
| `min_stressed_excess_return_pct` | The edge must survive 3× slippage. STT, exchange, SEBI, stamp and GST stay at dated rates: they are not uncertainties to stress | High-turnover candidates fail | Lowers pass probability in proportion to extra turnover |
| `one_sided_confidence` | Conventional 95%; Holm controls the family of up to 20 trials | The first Holm step is 0.25% per trial | With Holm over 20 trials, the detectable effect grows ×1.47 (×2.15 more data) |
| `materiality_margin_pct` | Zero keeps the statistical test and the economic floor separate | "Significantly above zero" can still be small in money | The strongest lever: at 3 y, true edge 4%: margin 0 passes 58%, margin 1 40%, margin 2 23% |
| `min_point_estimate_pct` | States the economically meaningful size after costs, fixed in advance | Arbitrary by nature | **Does not bind** at these sample sizes: with 3 y and σ_d 4%, a lower bound above zero already needs about 3.8%. It matters only for very low σ_d or long windows |

## Probability of passing (σ_d 4%, margin 0, floor 2%)

| Years | Autocorrelation | Test | True edge 0% | 2% | 4% | 6% | 10% |
|---|---|---|---|---|---|---|---|
| 3 | 0 | single trial | 4.6% | 21.4% | 53.5% | 82.9% | 99.8% |
| 3 | 0 | Holm, worst of 20 | 0.3% | 2.9% | 14.7% | 43.5% | 93.4% |
| 3 | 0.2 | single trial | 6.5% | 20.1% | 45.3% | 70.6% | 98.1% |
| 5 | 0 | single trial | 4.9% | 32.3% | 73.6% | 96.2% | 100% |
| 5 | 0 | Holm, worst of 20 | 0.4% | 4.9% | 32.2% | 73.2% | 99.8% |

"Not pass" at a true edge of zero to 4% is mostly INCONCLUSIVE, by design.

## Minimum detectable effect (reproduced)

`MDE = (z₀.₉₅ + z₀.₈₀) · σ_d / √T = 2.486 · σ_d / √T`. Assumes independent, identically distributed, roughly normal paired returns, known σ_d, one trial, and a fixed horizon. The table in EXPERIMENT_DESIGN §3 reproduced exactly.

- **Serial dependence:** AR(1) φ multiplies the MDE by √((1+φ)/(1−φ)): ×1.11 at 0.1, ×1.22 at 0.2, ×1.53 at 0.4. With φ 0.2 the 5-day block bootstrap passed a zero edge 6.1–6.5% of the time instead of 5%, so it is mildly optimistic. Longer blocks should be a declared sensitivity check.
- **Multiple testing:** Holm covers trials within one generation. It does not cover repeated generations reusing the same window; the holdout registry (M5) must.
- **Limited history:** real data is not yet available. Survivorship in a fixed universe biases levels, and a reused out-of-sample window stops being out of sample.
- **13-week shadow:** the MDE is about 20% a year at σ_d 4%. It is an operational robustness check (data arrives, jobs run, fills reconcile), never proof of superiority.

## To approve
Approve [EVALUATION_PROTOCOL](EVALUATION_PROTOCOL.md) and a risk policy, then set `approved_by` and a date in `evaluation_gates.yaml`.
