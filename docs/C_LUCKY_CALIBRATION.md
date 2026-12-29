# C-LUCKY fixture calibration log (M5-05)

Kept separate from the locked test (`tests/integration/test_demo_candidates.py`) so fixture
development stays visibly distinct from the evaluation it produced. All runs below are synthetic,
local, and used `trader.orchestration.backtest.run_window` directly (the same real two-arm paper
backtest the full pipeline runs) -- no fabricated `ArmResult` data anywhere in this log.

## Attempt 1: single-field parameter sweep, one window, one seed
`StrategyConfig` fields `max_names`/`hold_rank`/`target_weight`/`max_vol`, stepped by 1-5 multiples
of `researcher._STEP` in both directions, seed=20, window `start_index=600`, 260 sessions.
36 genuinely distinct real backtests. Best (lowest) one-sided p-value: **0.1463**
(`target_weight` one step down). Far from nominal significance.

## Attempt 2: broader single-field sweep, multiple windows/seeds
Extended multiples to 1-10, 4 start indices (400/500/600/700), 5 seeds (3/20/42/77/101).
~1500 real backtests planned; killed partway through (impractically slow at ~8-9s per genuinely
distinct backtest) after confirming the same pattern: best p-values clustering around 0.1-0.5,
nothing near 0.05. Conclusion: a deterministic backtest's response to a small, single-window
config change is too smooth/autocorrelated for a parameter sweep on one window to produce a
fluke at this scale.

## Attempt 3: two-field combinations, one window
Combined pairs of fields (multiples 1-3 each, both directions), seed=5, `start_index=600`.
Used to look for C-VOL candidates (attractive returns with guardrail-breaching risk) rather than
C-LUCKY directly -- found the `hold_rank=1` candidate used in `test_c_vol_*` (excess return 3.31%,
turnover ratio 2.44x the champion's own). Not useful for C-LUCKY: these perturbations are too
large to be "near-null."

## Attempt 4: one real, near-null step, replayed across many real windows (abandoned)
One single, genuinely small, real step (`target_weight` 0.10 -> 0.12, exactly one step from
`researcher._STEP`) was backtested against **20 overlapping real windows** of one long synthetic
dataset (seed=200, 1800 sessions), each window 260 sessions, `start_index = 400 + 60*i` for `i` in
`0..19`. One-sided p-values (bootstrap seed=1 throughout, `block_length=5`, `resamples=10_000`,
matching `trader.validation.protocol.p_value`'s defaults):

| start_index | p-value |
|---|---|
| 880 | 0.0296 |
| 580 | 0.0380 |
| 700 | 0.0974 |
| 400 | 0.1132 |
| 760 | 0.1160 |
| 820 | 0.1250 |
| 520 | 0.1267 |
| 460 | 0.1361 |
| 640 | 0.1510 |
| 1480 | 0.1948 |
| 1540 | 0.2116 |
| 1420 | 0.3001 |
| 940 | 0.3099 |
| 1060 | 0.3191 |
| 1360 | 0.4901 |
| 1000 | 0.6574 |
| 1120 | 0.8027 |
| 1240 | 0.8270 |
| 1300 | 0.8684 |
| 1180 | 0.8758 |

Two windows (880, 580) are nominally significant at the conventional one-sided 5% level, found on
the first attempt at this design. **Abandoned anyway**: all 20 trials here share one
`challenger_config_hash` (the same `target_weight=0.12` config, only the window differs), and
`trader.experiments.register`'s per-generation duplicate-hypothesis guard -- correctly, this is a
real safety property fixed as EL-032 this same session -- refuses to register the same challenger
config twice in one generation. This architecture's intended multiple-testing scenario is many
*different* candidate configs judged against *one* shared window (exactly what `run_generation`
itself registers in a single call), not one config replayed across many windows. The window
`start_index=880` is still useful, though: it is where attempt 1's single-field sweep design was
re-run, below.

## Attempt 5 (adopted): single-field sweep repeated at the informative window from attempt 4
The same 36-variant single-field sweep as attempt 1 (`max_names`/`hold_rank`/`target_weight`/
`max_vol`, 1-5 step multiples, both directions), seed=200, but now at `start_index=880` -- the
window attempt 4 showed was unusually informative for `target_weight` nudges. One-sided p-values
(same bootstrap settings as above):

| field | value | p-value |
|---|---|---|
| target_weight | 0.12 | **0.0296** |
| target_weight | 0.14 | **0.0415** |
| target_weight | 0.16 | 0.0729 |
| target_weight | 0.18 | 0.0729 |
| target_weight | 0.20 | 0.0729 |
| max_names | 6 | 0.0875 |
| target_weight | 0.08 | 0.7599 |
| target_weight | 0.02 | 0.7690 |
| target_weight | 0.04 | 0.7792 |
| target_weight | 0.06 | 0.7994 |
| max_names | 2 | 0.1880 |
| max_names | 4 | 0.2818 |
| max_names | 8 | 0.4408 |
| max_names | 12, 14, 16, 18, 20 | 0.6765 (all five identical: no further eligible names past rank 10 on this window) |
| hold_rank | 10 | 0.2390 |
| hold_rank | 5 | 0.6168 |
| hold_rank | 15, 25, 30, 35, 40, 45 | 1.0 (no behavioural difference from the champion on this window) |
| max_vol | every tested value (0.35-0.85) | 1.0 (not binding on this instrument set) |

2 of the 36 real, genuinely distinct configs are nominally significant at the conventional
one-sided 5% level. With `family_size=20`, Holm's step-down requires the lowest-ranked p-value to
clear `0.05/20 = 0.0025` and the second-lowest to clear `0.05/19 ~= 0.00263`; neither 0.0296 nor
0.0415 does. **Frozen as the locked fixture**: dataset seed 200 (1800 sessions), champion the
default `StrategyConfig()`, `start_index=880`, 260 sessions, generation `gen-c-lucky`, and the 20
configs listed in `tests/integration/test_demo_candidates.py`'s `_C_LUCKY_FAMILY` (both nominal
hits, the two closest near-misses, and a spread of the other 16 across all four fields
`researcher.propose` is allowed to touch -- not just the 2 that happened to look significant). No
further randomization: a change to any of these numbers is new exploration, to be logged here, not
a silent edit to the locked test.

## Attempt 6 (adopted): a second window, checked against materiality, not just the p-value

M5 review follow-up: both of Attempt 5's nominal hits turned out to also fall short of the gate's
own `min_point_estimate_pct` materiality bar (real point estimates of 1.18% and 1.44%, against a
2.0% bar) -- so the locked fixture, while a genuine and correct regression test of "never a false
PASSED," never actually exercised Holm's correction against a trial the real pipeline would
otherwise have read PASSED. This attempt deliberately checks both the p-value *and* the full
`trader.validation.gates.evaluate` verdict (at `confidence=0.95`, the fixed, non-rank-adjusted
level `evaluate_generation` actually uses) together, on the same seed=200 dataset, to find one.

Re-ran the same `target_weight`/`max_names`/`hold_rank` single-field steps from Attempt 5 at a
second window, `start_index=580` (260 sessions), alongside the original `start_index=880` as a
comparison point:

| field | value | window | p-value | excess_return_pct | turnover_ratio | drawdown_worsening_pp | stressed_excess_return_pct |
|---|---|---|---|---|---|---|---|
| target_weight | 0.12 | 880 | 0.0296 | 1.184% | 0.99 | -0.224 | 1.260% |
| target_weight | 0.14 | 880 | 0.0415 | 1.439% | 0.99 | -0.284 | 1.403% |
| target_weight | 0.16-0.20 | 880 | 0.0729 | 1.323% | 0.98 | -0.284 | 1.311% |
| max_names | 6 | 880 | 0.0875 | 3.038% | 0.66 | -0.876 | 3.209% |
| target_weight | 0.12 | 580 | 0.0380 | 1.217% | 0.94 | 0.068 | 1.332% |
| **target_weight** | **0.14** | **580** | **0.0214** | **2.038%** | **0.91** | **0.068** | **2.187%** |
| **target_weight** | **0.16-0.20** | **580** | **0.0229** | **2.081%** | **0.91** | **0.068** | **2.268%** |

(The full sweep, including every tested `target_weight`/`max_names`/`hold_rank`/`max_vol` value at
both windows and every non-nominal result, is in the calibration scripts' own run logs; every
other config at both windows stayed well above p=0.05, consistent with Attempts 1-2's finding that
this response surface is too smooth for most single-field steps to produce a fluke.)

Confirmed directly against the real gate, not assumed from the p-value alone (`confidence=0.95`,
matching `evaluate_generation`'s own fixed, non-Holm-adjusted level):

| field | value (window 580) | p-value | excess_return_pct | excess_lower_bound_pct | verdict | failed_gates |
|---|---|---|---|---|---|---|
| target_weight | 0.12 | 0.0380 | 1.217% | 0.078% | INCONCLUSIVE | `min_point_estimate_pct` |
| target_weight | 0.14 | 0.0214 | 2.038% | 0.461% | **PASSED** | `[]` |
| target_weight | 0.16 | 0.0229 | 2.081% | 0.455% | **PASSED** | `[]` |
| target_weight | 0.18 | 0.0229 | 2.081% | 0.455% | **PASSED** | `[]` |
| target_weight | 0.20 | 0.0229 | 2.081% | 0.455% | **PASSED** | `[]` |

`target_weight=0.14` and `0.16` (and, identically, `0.18`/`0.20` -- the champion's own `max_names`/
cash bounds saturate further weight increases on this window, so all four produce the same
decisions) both genuinely clear evidence, guardrails *and* improvement on their own nominal
merits. With `family_size=20`, Holm's step-down requires the lowest-ranked p-value to clear
`0.05/20 = 0.0025`; `0.14`'s 0.0214 does not, nor does `0.16`'s 0.0229 at rank 1
(`0.05/19 ~= 0.00263`).

**Frozen as a second, separate locked fixture** (the Attempt 5 fixture above is preserved
unchanged as its own regression test): dataset seed 200 (1800 sessions), champion the default
`StrategyConfig()`, `start_index=580`, 260 sessions, generation `gen-c-lucky-passing`, and the 20
configs listed in `tests/integration/test_demo_candidates.py`'s `_C_LUCKY_PASSING_FAMILY`
(`target_weight=0.14` and `0.16`, both genuinely PASSED pre-Holm; `0.12` as the closest near-miss;
the rest spread across all four fields, each swept at this same window and none anywhere near
nominal significance). `0.18`/`0.20` are omitted from the frozen family to avoid a redundant
duplicate-valued entry. No further randomization: a change to any of these numbers is new
exploration, to be logged here, not a silent edit to either locked test.
