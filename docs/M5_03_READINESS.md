# M5-03 next-stage readiness plan (read-only, not implemented)

Drafted 2026-12-28, at the close of the M5-02 synthetic calibration exercise (see
[SESSION_HANDOFF §13h](SESSION_HANDOFF.md#13h-conclusion-of-the-m5-02-synthetic-calibration-exercise-2026-12-28)).
**This is a plan, not an implementation.** Nothing here has been built, no config changed, no real data
fetched, no gate relaxed, no threshold moved. It exists so the founder can review the shape of the next
stage's work and its approval requirements before any of it starts, one item at a time, per CLAUDE.md's
"one milestone at a time" rule.

**Exception, 2026-12-28:** §1 (EL-031) was separately, explicitly authorized by the founder as a
bounded, synthetic-only implementation task after this plan was first drafted, and has since been
implemented for rule-based decisions. §1 below is updated to say so. Every other section remains
exactly what it was: a plan, not yet authorized, not yet started.

## Why this plan exists now, not sooner

M5-02 (shadow runs) is implemented but not accepted: acceptance is blocked by the absence of an authentic,
validated PASS-to-shadow witness (§13h). That blocker is internal to the synthetic calibration work and
does not by itself require new data, licensing, or evaluation infrastructure to resolve — in principle, a
future synthetic fixture could still reach a genuine `PASSED` verdict and exercise the real
`start → advance → close → verify` path. This document instead looks past that gap, at what M5-03
(approval binding and promotion) and anything beyond it will need regardless of how M5-02 itself is
eventually resolved — because several of those needs (data licensing chief among them) take long enough to
resolve that surfacing them now, read-only, is more useful than waiting.

## 1. EL-031: feature-level provenance (implemented for rule-based decisions, 2026-12-28)

**Updated 2026-12-28.** Closed for `StrategyConfig` rule-based decisions, the only decision path this
codebase has today: `trader.orchestration.integrity.scan_feature_provenance` independently re-derives
`mom_126_5`, `trend_100`, `vol_60` and each session's `regime_on` index directly from the dataset
snapshot's own bars and corporate actions — never by calling `features.build.compute` or
`data.universe.MarketIndex`, and never by re-running the production pipeline and comparing outputs (a
same-code "replay" would reproduce a bug baked into shared code identically every time). It is folded
into the existing `leakage_findings` count at both call sites (`learning_loop.evaluate_generation`,
`shadow.check_eligibility`) — no new gate, no new threshold, no existing verdict changed. See `BUGS.md`'s
own 2026-12-28 section and `tests/unit/test_feature_provenance.py` (14 tests: a clean control agreeing
with the real feature builder, a late-available lookback bar, a true data gap, a wrong calendar offset, a
future-announced corporate action, directly tampered evidence, an excluded/`BLOCKED` candidate, and a
`regime_on` mismatch — two of which show the pre-existing `scan_leakage` check finding nothing on the
identical row). Measured overhead on a real fixture (10 instruments, 500 decisions): ~126 ms/call, against
~3.4 ms/call for the pre-existing `scan_leakage`+`scan_label_maturity` combined — run once per not-yet-
judged trial, not in a hot per-decision loop.

**What remains open, stated plainly:** this closes the gap only for the feature set
`features/build.py` actually computes today. It does **not** independently re-derive anything about a
fitted model, scaler, or forecast pipeline — there is no learned-model decision path in this codebase yet,
so there is nothing of that kind to re-derive. The day `trader.learning`'s registry produces a model that
feeds a candidate's decisions, this item reopens for that model's own feature/training provenance
specifically; closing today's rule-based gap does not imply that one would be covered automatically.

## 2. Data licensing

**Current state (D-01, D-11):** no EdgeCore code has been copied or relicensed; ownership of any ported
logic needs confirming before any port. An Apache-2.0 license is prepared for this repository's own code
but has not been published, and confirming code ownership is a precondition, per the founder's own standing
instruction. Neither item blocks M5-03's own implementation, but both block any public release or any reuse
of EdgeCore logic, and should be resolved before either is attempted.

**Needed before real-data work (D-04, D-05):** no real data source or real-data universe is approved. Per
`docs/DATA_COVERAGE_COST.md` (checked 2026-12-23, public pages only, no account/token/download made):
Upstox's usage policy permits private backtesting, ML research, and private paper trading, with no
redistribution; NSE's End of Day data is a separate paid product whose research-use terms were not reviewed
in detail. Licence terms for private research use are the gating question here, not the data's accuracy —
see §3 and §4 below for that.

## 3. Point-in-time historical data

**Current gap:** no real source has verified adjustment behaviour (splits, bonuses, dividends), delisted
and suspended security coverage, or point-in-time index/universe membership. The synthetic generator models
all three deliberately (raw prices plus explicit, planted corporate actions, delistings, and membership
changes); a real source's silence on any of these is a real, unresolved risk of survivorship bias or
look-ahead bias that cannot be assumed away. `DATA_COVERAGE_COST.md` found no official statement either way
for Upstox or NSE on any of these three points as of the date checked.

**What verifying this would look like (not started):** a written, source-cited confirmation of each
behaviour for whichever source is eventually chosen (D-05), likely requiring either direct correspondence
with the provider or a small, explicitly-scoped technical spike against real historical data under written
approval — never an assumption. A provider whose adjustment or delisting behaviour cannot be confirmed
should not be treated as usable for research that depends on long historical windows.

## 4. Corporate actions

**Current gap:** announcement-dated corporate actions (the exact date a split, bonus, or dividend was
publicly announced, as distinct from its ex-date) are unverified for both candidate real sources.
`decide()`'s point-in-time discipline (`available_at <= cutoff`, CLAUDE.md invariant 3) depends on knowing
not just that a corporate action happened, but exactly when it became knowable — a real source that only
supplies ex-dates, without announcement timing, would force either a conservative (and possibly wrong)
assumption or a narrower real-data scope that excludes instruments with ambiguous timing.

**Relationship to EL-026 / ADR-026:** the synthetic engine already resolves suspended and delisted names to
an explicit exit price rather than dropping them (avoiding survivorship bias by construction, per the
founder's own instruction, ADR-026). A real source needs the same property — delisted and suspended names
must remain labelable, not silently excluded — which depends on the point-in-time coverage from §3.

## 5. Transaction costs

**Current state (EL-005, EL-006):** the execution cost model (STT, stamp duty, GST, exchange and SEBI
charges) is implemented and tested against hand-calculated fixtures (PR-04, M2), but stamp duty rounding,
GST base, and DP charges are not verified against a real contract note, and non-synthetic simulation is
currently refused for exactly this reason. Exchange charge schedules are only modelled from 2024-10-01
onward; BSE rates are not modelled at all (NSE only). Both are open, named limitations, not silent gaps.

**What closing this would look like (not started):** obtaining and checking a small number of real contract
notes against the cost model's own computed charges, for the exact charge schedule dates and segments the
real-data work would actually use, before any real-data simulation is unblocked. This is a narrow,
bounded verification task, not a cost-model rewrite — the model's structure (itemized, integer paise,
ADR-004) is not in question, only specific rates and rounding rules.

## 6. Independent evaluation

**Pattern established at M2/M3/M4 (and intended for M5):** each milestone's own report includes an
"Independent review" section before the founder's acceptance — a second pass, separate from the
implementation work itself, checking the milestone's claims against its own tests and evidence before
asking the founder to accept it. M5's own equivalent review has not yet been written; §12 of
`docs/SESSION_HANDOFF.md` already names "Independent review, M5 report, then stop for acceptance" as a
required step before M5 closes, same as M2, M3, and M4.

**What this would look like for M5 specifically:** given §13h's conclusion (every synthetic lifecycle run
this milestone reached `INCONCLUSIVE` or `REJECTED`, never `PASSED`), an honest M5 independent review would
need to state plainly that the shadow-mechanics legs have only been exercised against the test-only
bypass-eligibility trial, not against a real, eligible, genuinely-passed one — the same limitation this
document and §13h already state. Writing that review is a documentation task once M5-02's own status is
settled; it is not blocked on anything in §§1-5 above.

## 7. Remaining approval requirements before any promotion or real-data work

These are founder-only actions; nothing here can be done by an assistant, and this plan does not propose
to do any of them:

- **D-08 (evaluation gates):** the real `evaluation_gates.yaml` (as opposed to the synthetic test fixture
  used throughout this calibration work) is still not activated. `approved_by` is set by the founder, by
  hand, in the file — never by an assistant — and only once the protocol and promotion-approval questions
  D-08 leaves open are actually resolved.
- **D-09 (real-data risk limits):** `paper-v1.proposed.yaml` remains open and unusable regardless of
  approval, since §§2-5 above (data rights, point-in-time coverage, corporate actions, transaction costs)
  are all still open; approving the risk limits themselves does not unblock real-data use on its own.
- **D-10 (shadow minimum):** 13 weekly reviews and 30 matured decisions remain provisional, per the
  founder's own amendment — an operational check, not a gate, until the founder says otherwise.
- **M5-03 (approval binding and promotion) and M5-04 (rollback):** both need the founder's own, separate
  authorization of their own implementation plans before any code is written for them — this document is
  not that authorization, and does not request it.
- **`approved_by` generally:** every promotion-adjacent approval field in this codebase (risk policy,
  evaluation gates, trial promotion) is set by the founder by hand; CLAUDE.md invariant 5 ("only a human
  approves a promotion, bound to exact hashes; no auto-promotion") applies to all of them, without
  exception, regardless of how strong any future trial's measured results are.

## Explicitly out of scope for this document

No code, configuration, or data changes. No fixture calibration, threshold change, or full-suite rerun. No
real-data fetch of any kind — this document was prepared entirely from documents already in this repository
(`BUGS.md`, `CHANGELOG.md`, `docs/DECISIONS.md`, `docs/DATA_COVERAGE_COST.md`, `docs/SESSION_HANDOFF.md`),
not from any new external lookup. No activation, promotion, or push. This is a plan for the founder's
review; execution of any item above requires its own, separate go-ahead.
