# EdgeLoop v0.1 Research Preview — master roadmap

Planning document only. No UI redesign, packaging work, licensing action, or publishing has started.
Nothing here authorizes any of those; each milestone below still needs its own, separate founder
go-ahead, exactly as every milestone before it has (CLAUDE.md's "one milestone at a time," D-08/D-09/D-10
precedent). **RP-1 (engine completion) must be reviewed by the founder before RP-2 or later starts** — this
is an explicit instruction, not a suggestion; this document stops short of planning RP-2's content in the
same depth as RP-1 for exactly that reason.

## What "v0.1 Research Preview" means

A public, downloadable, local-first research and paper-trading tool that demonstrates the full
`data → features → scout → signals → risk → execution → portfolio → journal` and
`learning → validation → registry → shadow → approval → promotion/rollback` loop, entirely on synthetic
data, with every existing safety invariant (CLAUDE.md items 1–9) intact and visibly enforced in the UI.

**What it explicitly is not, and must never claim to be:**
- No licensed or real market data of any kind ships with it or is fetched by it. Synthetic data only.
- No broker credentials, API keys, or order-capable connection of any kind.
- No live or real-money execution path — this is categorically out of scope, not just unfinished (CLAUDE.md
  invariant 1).
- No claim, implied or explicit, of demonstrated profitability, edge, or real-market performance. Every
  demo result is a synthetic-data research exercise and must be labeled as such everywhere it appears —
  in the UI, the README, release notes, and any example output.
- No real git remote or public push until RP-4's security/secret audit and RP-4's licensing check both
  pass (D-12 already requires this; this roadmap does not loosen it).

## Current state (as of local checkpoint `f8f7662` + this session's uncommitted work)

- M0–M4 and M5 Section 1 (M5-05…M5-08): done and founder-accepted (D-13…D-16).
- M5-02 (shadow runs): implemented, but **not accepted** — every synthetic trial run through the real
  lifecycle so far has reached `INCONCLUSIVE`/`REJECTED`, never `PASSED`, so the `start → advance → close →
  verify` legs have never been exercised end to end against a genuinely eligible trial (TASKS.md).
- M5-03 (approval binding/promotion) and M5-04 (rollback): mechanics **implemented and verified**
  (this session); acceptance remains **blocked**, honestly, because no real trial has ever reached a
  genuine `PASSED` verdict — see `docs/ENGINE_READINESS_MATRIX.md`. No further calibration search for
  one is in scope for the research preview (see "RP-1" below, corrected this session). UI-06 (Approval
  Centre): **not started** (`todo`), the actual remaining blocker before RP-1 can be accepted.
- M6 (launcher, backup/restore, packaging, security/secret audit) and its UI items (UI-07…UI-10): **not
  started** (`todo`).
- EL-031 (feature-level provenance) and the point-in-time ingestion guardrail are both now in place for
  the rule-based decision path and the data-ingestion contract respectively (this session's work).
- D-10 (shadow minimum), D-08 (evaluation gate activation/`approved_by`), D-04/D-05 (real-data
  universe/source) all remain explicitly **open** founder decisions. D-11 (licence ownership
  confirmation) was **resolved 2026-12-29** — see `docs/DECISIONS.md`; D-12 (git remote) and
  publication remain separately open, gated on the founder's own final approval.

## RP-1: Engine completion (must be reviewed before anything below starts)

The goal is not "ship a model" — M5-02's own unaccepted status already shows no synthetic trial has
earned a real promotion on its merits, and that is expected, not a defect. The goal is: **the full
learn → validate → shadow → approve → promote → rollback loop must be mechanically complete, and the
pipeline's honest rejection/inconclusive outcomes and the resulting blocked promotion must be
demonstrated end to end on synthetic data** — not manufactured into a `PASSED` verdict. **Corrected
this session: no further calibration search is required for the v0.1 research preview**, and none was
run. A public preview that stops at "shadow runs exist" without ever showing the approval path's real,
honest refusal is not actually demonstrating the engine's main point; showing a fabricated `PASSED`
would demonstrate the wrong thing entirely.

| Item | Scope | Acceptance criteria |
|---|---|---|
| **M5-03: Approval binding and promotion** | A human-only approval action binds to the exact champion/challenger hashes of a shadow run whose eligibility and reproducibility are independently re-derived at approval time, never trusted from a stored string; promotion swaps the champion in the paper-trading sandbox only. No auto-promotion (CLAUDE.md invariant 5) | **Implemented and verified this session.** `approved_by` is set only by an explicit human action, never programmatically; promotion is refused if the shadow run is not closed, is empty, is not genuinely eligible right now (re-derived via `shadow.check_eligibility`), does not reproduce (re-derived via `shadow.verify`), or is stale/duplicate; acceptance (an actual approval of a genuinely `PASSED` trial) remains blocked, honestly, until one exists — see `docs/ENGINE_READINESS_MATRIX.md` |
| **M5-04: Rollback** | Reverts a promotion to the exact previous champion, ledger and audit trail unaffected, and the restored baseline is always a real, resolvable run — never `null` | **Implemented and verified this session.** A promote-then-rollback round trip leaves every ledger entry, decision, and audit event exactly as it was pre-promotion except the champion pointer itself; the very first promotion's own "prior" value resolves to the real baseline champion's run |
| **UI-06: Approval Centre** | Read/act surface for the above — shows the shadow run's full evidence (gate results, per-arm divergence), requires an explicit human click to approve, shows rollback as a first-class, equally-visible action | **Not started.** The actual remaining blocker before RP-1 can be accepted — see "Sequencing summary" below |

**Acceptance criteria for RP-1 as a whole:** the full loop (`data → ... → journal`,
`learning → validation → registry → shadow → approval → promotion → rollback`) executes end to end on
synthetic data, demonstrating honest rejection/inconclusive outcomes and blocked promotion wherever
that is what the real evidence supports, with no manual intervention beyond the one required human
approval click whenever a genuine approval is actually possible; every existing
risk/leakage/reproducibility/integrity gate from M1–M5 Section 1 and this session's EL-031/provenance work
remains intact and is exercised, not bypassed; `docs/DECISIONS.md` D-10 (shadow minimum) and
D-08 (gate activation) are either resolved or explicitly still marked open in whatever ships — never
silently assumed. ML remains research-only throughout (D-14); no model is promoted or activated.
**This milestone is presented to the founder for review before RP-2 or later begins.**

## What can proceed safely in parallel with RP-1, and with Upstox/NSE provider clarification pending

Provider clarification is irrelevant to a synthetic-only preview — none of the items below touch real
data, a provider, or a credential, so none of them are blocked by it, and none of them need to wait for
it. They may start once the founder has reviewed RP-1 (per the explicit instruction not to start UI
redesign before that review), but their own planning/prep work is listed now so RP-1's review is not a
bottleneck for everything else.

| Milestone | Scope | Acceptance criteria |
|---|---|---|
| **RP-2: UI/UX polish** (M6's UI-07…UI-10, informed by RP-1's new Approval Centre) | Onboarding wizard (UI-07), Command Centre/Agent Activity (UI-08), settings/import/safe-export (UI-09, confirms restricted-export stays blocked — D-04/rights still open, so this UI must not expose an import/export path around that), accessibility/responsive pass (UI-10) | Each item's own existing TASKS.md acceptance test (usability criteria / e2e / axe + screenshots) passes; every screen states "synthetic data" or "paper trading, no real execution" wherever it could otherwise be misread |
| **RP-3: Release packaging** (M6-01, M6-03, M6-04) | Launcher start/status/stop, backup/restore, fresh-clone packaging verification | Duplicate-launch and port-conflict tests pass; a restore drill actually restores; a fresh clone launches with no manual setup beyond the documented one-time install |
| **RP-4: Security and licensing checks** (M6-05, D-11, D-12) | Dependency/secret audit (M6-05); confirm code ownership and finalize the Apache-2.0 licence text (D-11 — **resolved 2026-12-29**, see `docs/DECISIONS.md`); only after both pass, lift D-12's "no git remote" (D-12 — still open, gated on the founder's own separate final publication approval) | Audit result is clean or every finding is triaged with a written disposition; licence confirms EdgeLoop's own code only (no EdgeCore, no market data) covered; the repository is not pushed anywhere public until this milestone's own acceptance is met |
| **RP-5: End-to-end synthetic demo** (the "First demo" script already sketched in `docs/IMPLEMENTATION_PLAN.md`, corrected here) | Seeded run across the planted failure modes → open a HOLD/BLOCKED decision → Critic groups a loss cluster → evaluate C-LEAK (rejected), C-CLONE (inconclusive), **C-VOL (rejected on `max_turnover_ratio` — a rejection control demonstrating the turnover gate, not a passing candidate; see BUGS.md EL-034)**, C-LUCKY (blocked by `multiplicity_correction`) → attempt approval against the real `promotion.approve()` path and show its honest refusal (not genuinely eligible) → audit trail, all narrated for a newcomer. No fabricated/constructed `PASSED` trial — corrected this session, per the explicit instruction that no further calibration search is in scope | A person with no prior EdgeLoop context can run the documented demo script to completion and see every safety gate fire exactly where the script says it will, with no manual data-fixing, and never sees a rejection control, an inconclusive result, or a blocked promotion misrepresented as a pass |

## What must remain blocked, not merely deferred

These are not "later milestones" — they are explicitly out of scope for v0.1 and need their own, separate
founder decision before ever becoming a milestone at all:

- **Any real-data provider integration** (Upstox, licensed NSE EOD, or anything else) — blocked on D-04/
  D-05 (still open) and on direct confirmation from the provider itself (the Upstox clarification currently
  pending; the NSE licensing cost/terms still only partially confirmed). The point-in-time ingestion
  guardrail built this session exists precisely so that, whenever this is eventually unblocked, a real
  provider adapter has a fail-closed contract to be built against — it does not itself unblock anything.
- **Any live or real-money execution path** — permanently out of scope (CLAUDE.md invariant 1), not a
  future milestone.
- **Any promotion using real data or claiming real profitability** — RP-1's promotion/rollback loop is
  built and demonstrated on synthetic data only; using it with real data is a separate, future, and far
  larger decision, not implied by RP-1's completion.
- **Publishing or distributing the repository publicly** — blocked until RP-4 passes and the founder
  explicitly says so. Reviewing RP-1 does not imply authorization to publish; RP-4's own acceptance is the
  actual gate for that, and even then, publishing itself needs an explicit go-ahead, not an inferred one
  from a milestone passing.

## Sequencing summary

```
RP-1 (engine completion: M5-03/M5-04 hardened and verified, UI-06 remaining — no PASSED demo required)
   │
   ▼  <<< founder review of RP-1, required before anything below starts >>>
   │
   ├── RP-2 (UI/UX polish)         ─┐
   ├── RP-3 (release packaging)    ─┼── can run in parallel with each other
   ├── RP-4 (security/licensing)   ─┤   and with provider clarification (irrelevant to a synthetic-only
   └── RP-5 (synthetic demo)       ─┘   preview either way)
          │
          ▼  <<< RP-2 through RP-5 each pass their own acceptance criteria, AND RP-4 specifically clears
          │       the security/secret audit and licence question >>>
          │
   Explicit founder go-ahead to publish (never inferred, never automatic)
```

Existing validation gates, approval boundaries, and every recorded verdict (M5-02's unaccepted status
most of all) are unchanged by this roadmap — it sequences work that still has to happen, it does not
relax anything that already exists.
