# Evaluation protocol (version 1, provisional)

Not approved. No real-data strategy can be promoted until the founder approves this protocol **and** a
risk policy. Values live in [`evaluation_gates.yaml`](../configs/experiments/evaluation_gates.yaml);
`evaluation_gates.synthetic.yaml` is a separate test fixture and is refused for non-synthetic data.
Thresholds are never loosened after a test result has been seen.

## Arms, benchmark and observations
- **Benchmark for every gate: the champion**, run by the validator on the same snapshot, start portfolio,
  calendar, execution model, charges, slippage and risk policy. Cash and the equal-weight eligible
  universe are reported for context only and gate nothing. A licensed total-return index is unavailable.
- Return: `r_t = NAV_t / NAV_(t-1) − 1`, NAV net of all charges, valued at the official close. No external flows.
- Paired observation: `d_t = r_challenger,t − r_champion,t`, one per session.
- Annualised excess (%): `E = 100 × 252 × mean(d_t)` (arithmetic).
- A **decision** is one weekly decision date. Ten stocks on one date are one observation, not ten.
- A decision is **matured** when the open of session `t+6` is available (entry at `t+1`, 5-session label).

## The eight gates
| Field | Default | Unit and formula | Failure |
|---|---|---|---|
| `min_oos_years` | 3 | out-of-sample sessions / 248 | INCONCLUSIVE |
| `min_matured_decisions` | 150 | count of matured weekly decision dates in the out-of-sample window | INCONCLUSIVE |
| `max_drawdown_worsening_pp` | 2.0 | `100 × (MDD_challenger − MDD_champion)`, `MDD = max(1 − NAV_t / running peak)` | REJECTED |
| `max_turnover_ratio` | 1.00 | `T_challenger / T_champion`, `T = Σ(buy + sell notional) / 2 / mean NAV / years` | REJECTED |
| `min_stressed_excess_return_pct` | 0.0 | `E` with both arms rerun at the stress slippage | REJECTED |
| `one_sided_confidence` | 0.95 | level of the lower bound on `E`; family-wise `α = 0.05` under Holm | – |
| `materiality_margin_pct` | 0.0 | lower bound of `E` must be **strictly above** this | INCONCLUSIVE |
| `min_point_estimate_pct` | 2.0 | `E` must be at least this | INCONCLUSIVE |

A champion with zero turnover makes the ratio undefined: report INCONCLUSIVE.

## Stress assumption
15 bps **per side**: every simulated buy fills 15 bps above the open and every sell 15 bps below. It
replaces the 5 bps base, it is not added to it. Statutory levies and broker charges stay at their dated
values. Both arms are stressed.

## Statistics (pre-registered)
- Paired circular block bootstrap on `d_t`, block 5 sessions, 10,000 resamples, seed recorded at
  registration. Blocks of 10 and 20 are reported as sensitivity checks and cannot rescue a failure.
- One-sided p-value for `E > materiality margin` from the centred bootstrap (`protocol.p_value` applied
  to `d_t − margin/252/100`).
- Holm step-down over **all** declared trials in the generation (at most 20), including failed and
  abandoned ones (`protocol.holm_rejections`). The first step tests at `0.05 / 20 = 0.0025`.
- The bootstrap passed a zero edge about 6% of the time at autocorrelation 0.2 (nominal 5%): mildly optimistic.

## Is 150 matured decisions feasible?
Yes for a historical walk-forward with enough history; no for forward-only evidence in under three years.

| Component | Sessions |
|---|---|
| Feature warm-up | 252 |
| Initial training window (assumed; models are M3) | 504 |
| Purge (label ends at `t+6`) | 6 |
| Embargo | 5 |
| Three years out of sample | 744 |
| **Total** | **1,511 (about 6.1 years)** |

- Three years hold about 156 decision weeks; the last label or two cannot mature, leaving roughly 154.
  The margin over 150 is only a few weeks, so skipped weeks matter.
- Purge and embargo are applied to **training** rows next to each test fold. In expanding walk-forward they
  cost a one-off gap before the first fold, not test decisions. A design that embargoes test rows at every
  fold boundary would lose about one decision per fold and, with quarterly folds, fall below 150. Don't.
- The history must be point-in-time and survivorship-free. No approved source provides that yet
  ([DATA_COVERAGE_COST](DATA_COVERAGE_COST.md)), so real evaluation is infeasible today.
- A 13-week shadow yields about 13 decisions: an operational check, never evidence of superiority.

Power, dependence and pass-rate tables: [EVALUATION_GATES_PROPOSAL](EVALUATION_GATES_PROPOSAL.md).

## The decision rule (exact precedence)

Gates are checked in this order. The first failing group decides the outcome; later groups are not
consulted once one has failed, and a group that passes never overrides an earlier failure.

1. **Integrity** (`integrity.*`) — any leakage finding, any risk-gate violation in the simulated run,
   or a failed independent reproduction of the challenger's result ⇒ **REJECTED**. Not tunable, not
   subject to Holm, checked before any statistic is computed.
2. **Evidence** (`evidence.*`) — fewer than `min_oos_years` of out-of-sample sessions, or fewer than
   `min_matured_decisions` matured weekly decisions ⇒ **INCONCLUSIVE**. A trial that never accumulated
   enough history makes no claim either way.
3. **Guardrails** (`guardrails.*`) — `max_drawdown_worsening_pp` or `max_turnover_ratio` exceeded, or
   `min_stressed_excess_return_pct` not met at the stress slippage ⇒ **REJECTED**. A champion with zero
   turnover makes the turnover ratio undefined: that single guardrail is then skipped (not REJECTED on
   a division by zero) and the trial proceeds to the improvement check on the remaining guardrails.
4. **Improvement** (`improvement.*`) — compute the Holm-adjusted `one_sided_confidence` lower bound of
   `E` (annualised excess %) from the block bootstrap. ⇒ **PASS** only if that lower bound is strictly
   above `materiality_margin_pct` **and** the point estimate of `E` is at least `min_point_estimate_pct`.
   Either condition failing alone, with no integrity, evidence or guardrail failure, ⇒ **INCONCLUSIVE**
   (insufficient evidence is never REJECTED).

So the only route to **PASS** is: integrity clean, evidence sufficient, every applicable guardrail
intact, and the improvement bound clears both the statistical and the economic bar. Everything else is
either REJECTED (an active defect or breach) or INCONCLUSIVE (not enough shown either way) — never a
third, ambiguous outcome, and never a numeric score in between.

## Trial registration and preventing test-set reuse

**Registered trial families.** Before any out-of-sample result is computed, a trial is registered: its
`generation_id`, a `trial_id`, the exact feature manifest hash, split definition, model configuration
(or hyperparameter grid, for a sweep counted as one family), source revision and the locked evaluation
window's fingerprint (dataset snapshot hash + session range) are written to an append-only trial log
before the challenger is run against the held-out window. `max_trials_per_generation: 20` counts every
row registered in that generation — registration is what creates a trial, not a result being liked.

**Recording unsuccessful trials.** The same row is updated (append-only: a new row referencing the
original, never an edit) with the outcome — PASS, REJECTED, INCONCLUSIVE or ABANDONED — once known.
Abandoning a trial after registration (stopping a run early, or simply never finishing it) still counts
toward the generation's Holm denominator; there is no way to shrink the correction by not finishing a
trial that was going badly.

**Preventing repeated optimization against the same held-out window.** Each registered trial's locked
evaluation window is checked against a holdout registry keyed by strategy/model lineage. Once a window
has been evaluated (any outcome) for a lineage, a later trial in the same lineage against the *same*
window is flagged `window_reused` and is downgraded to INCONCLUSIVE regardless of its statistics —
seeing a window's result and then tuning against it is leakage by construction, whatever the next
number says. A legitimate re-test must roll forward to a strictly later, not-yet-evaluated window
(the walk-forward step), not re-score the one already seen. This registry is the right place for the
gap the proposal doc flags: "Holm covers trials within one generation. It does not cover repeated
generations reusing the same window." Implementing the registry itself (storage, the lineage key, the
`window_reused` check) is M4/M5 scope, same as activating D-08; this section specifies the rule it must
enforce so the design can be reviewed now, before any of that is built.

**Built in M4** as `trader.experiments` (moved up from the original M5 plan, per founder instruction,
ahead of allowing repeated experiments) and `trader.orchestration.learning_loop`. One refinement found
during implementation and not spelled out above: several trials in *one* generation legitimately share
the same locked window (that is exactly what Holm's correction, not the holdout registry, is for), so
the `holdout_windows` table and `window_reused()` check also carry a `generation_id` and exclude the
generation currently being judged — only a *later* generation re-scoring an already-judged window is
downgraded to INCONCLUSIVE. The gates themselves are still only wired against
`configs/experiments/evaluation_gates.synthetic.yaml`, a synthetic-only test fixture with the `min_oos_years`/
`min_matured_decisions` minimums relaxed (1 year / 20 decisions, for test speed) from D-08's provisional
3 years / 150 decisions — the real, founder-facing `evaluation_gates.yaml` still has `approved_by` unset
and is refused for anything but a `synthetic_only` run.
