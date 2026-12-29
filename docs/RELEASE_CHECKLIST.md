# Release checklist: v0.1 Research Preview

Tracks RP-2 (UI polish), RP-3 (release packaging), RP-4 (security and licensing) and RP-5 (the
fuller narrated demo) from `docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md`. Nothing on this list
authorizes publishing by itself --
the roadmap's own sequencing diagram and D-12 require an explicit founder go-ahead that is never
inferred from items here being checked off.

## RP-3: release packaging

- [x] **Launcher start/status/stop** -- `edgeloop status`/`stop` added; `start` writes a PID+port
  lock under `<data_dir>/run/server.json`. `tests/integration/test_launcher.py`,
  `tests/integration/test_launcher_cli.py`.
  - [x] `stop`'s graceful shutdown (2026-12-29 founder follow-up): verifies the lock's pid+start-
    time fingerprint still identifies the same process (so a reused pid is treated as stale, not
    signaled), sends one SIGTERM, polls against a monotonic deadline, clears the lock only if it
    still names the pid just stopped (protects a concurrent `start`'s newer lock), and never
    escalates to SIGKILL -- a timeout raises `ShutdownTimeout` and leaves the lock in place.
    Verified against a real subprocess: clean exit, repeated `stop`, and an ignored-SIGTERM
    timeout that does not escalate. Live drill: `start` → `status` → `stop` → repeated `stop` in
    an isolated synthetic workspace, audit chain intact afterward (83 events).
- [x] **Duplicate-launch and port-conflict handling**, verified live (not just unit-tested): a
  second `start` against the same data directory is refused with `ALREADY_RUNNING`; a second
  `start` on the same port from an unrelated data directory is refused with `PORT_IN_USE` -- two
  distinct, correctly worded failure modes.
- [x] **Backup and restore** -- `edgeloop backup`/`restore`, `src/trader/cli/backup.py`. Backup
  uses SQLite's own online backup API (safe while a server is running); restore refuses a
  non-empty target without `--force` and re-verifies the audit hash chain automatically.
  `tests/integration/test_backup_restore.py`.
  - [x] **Restore drill against an isolated synthetic workspace**, run twice: once against
    `tmp_path` in the automated test suite, once live against a real synthetic paper run in a
    scratch directory outside the repository -- both times the restored copy reproduced the exact
    same run id, NAV, cash, drawdown, and an intact audit chain.
- [x] **Fresh-install instructions** -- `README.md`'s "Run it" section, exercised literally: a
  real `git clone --local` into a scratch directory, then only the documented steps (`uv sync
  --frozen`; `npm --prefix frontend ci --ignore-scripts && npm run build`; `paper demo`; `start`),
  with no manual setup beyond those four commands. Reran a second time including `status`,
  duplicate-launch, `backup` and `restore` on that same fresh clone.
- [x] **Reproducible synthetic demo** -- `docs/SYNTHETIC_DEMO.md`; `--seed 7 --sessions 120`
  reproduces the identical NAV/cash/drawdown across independent clean data directories, confirmed
  live twice.

## RP-4: security and licensing

- [x] **Secret audit** -- tracked files and the full 40-commit git history scanned for real
  secrets, tokens, and credential-shaped values; none found. `docs/SECURITY_AUDIT_RP4.md`.
- [x] **Dependency vulnerability audit** -- `pip-audit` (backend, run inside the project's actual
  Python 3.12 environment) and `npm audit` (frontend). One backend finding (`lightgbm`
  CVE-2026-92786, no fix published yet), triaged and accepted: EdgeLoop never loads a model file
  from an untrusted source. Frontend: zero findings. `docs/SECURITY_AUDIT_RP4.md`.
- [x] **Licensing audit** -- full dependency closure (52 backend packages, 3 frontend runtime
  packages) is Apache-2.0/BSD/MIT/ISC/PSF-2.0/MPL-2.0 throughout; no GPL or AGPL dependency.
  `frontend/package.json` given an explicit `Apache-2.0` license field to match `LICENSE`/
  `NOTICE`. `docs/SECURITY_AUDIT_RP4.md`.
- [x] **D-11: code ownership confirmed, Apache-2.0 text finalized** -- **resolved 2026-12-29.**
  The founder confirms no third-party project code has been reused anywhere in EdgeLoop and
  approves Apache-2.0 licensing for EdgeLoop's original code; recorded in `docs/DECISIONS.md`.
  `LICENSE`/`NOTICE` were already prepared and are unchanged by this decision.
- [x] **D-12: lift "no public git remote"** -- **resolved 2026-12-29.** The founder approved
  publication of release candidate `4dfa12a` as a clean source snapshot to `yellowbadge/edgeloop`,
  separate from this local repository's full 45-commit history, which stays private.

## RP-2: UI-07..UI-10 (onboarding, Agent Activity, settings boundaries, accessibility/responsive)

- [x] **UI-07: first-run onboarding** -- `frontend/src/views/Onboarding.tsx`, a 3-step dialog
  shown once per browser (`localStorage`), with Back/Next/Skip and a correct `role="dialog"`
  `aria-modal`. Explicit that this build is simulation-only, with no broker and no order-capable
  credential. `frontend/src/views/Onboarding.test.tsx`; `App.test.tsx`'s onboarding test confirms
  it reappears on a real browser-restart-shaped reload until dismissed, then stays dismissed.
- [x] **UI-08: real Agent Activity** -- `CommandCentre.tsx`'s new `AgentActivity` panel merges
  real risk-gate events, Critic findings and promotion events from `/research/findings` and
  `/promotion/history` into one newest-first, capped feed -- no placeholder or mock data.
  `CommandCentre.test.tsx`'s `buildActivity` tests.
- [x] **UI-09: safe settings/export boundaries** -- confirmed on every one of the 7 tabs: no
  `<input type="file">` and no export/download/upload control anywhere in the UI. The Settings
  page states explicitly that there is no upload, export, or broker-connection control, and none
  is planned -- every dataset and run is produced by the CLI; this UI only reads what the CLI
  already produced. `App.test.tsx`'s UI-09 test.
- [x] **UI-10: responsive layout and accessibility** -- a real `axe-core` audit (not a lint rule)
  against the live running app, every one of the 7 tabs, in both light and dark theme: **zero
  violations**, 34-44 passes per tab. Found and fixed four genuine issues along the way:
  insufficient color contrast (`--warn`, `--text-faint` in light theme; `--text-faint` in dark
  theme), content outside any ARIA landmark (topbar promoted to a `<header>`), empty table
  headers, and a skipped heading level on three pages. Also fixed a real, independently-found
  bug while verifying Settings: the topbar's theme toggle and the Settings page's theme selector
  each called `useTheme()` as separate, unsynchronized `useState` -- changing the theme in one
  left the other showing a stale value until it next remounted. `useTheme` now reads from one
  shared module-level store (`useSyncExternalStore`), so every consumer updates together.
  Responsive layout checked visually at tablet (768px) and mobile (390px): sidebar nav collapses
  to a wrapping top row, stat tiles stack, tables scroll horizontally and are keyboard-focusable
  (`tabIndex` on the shared `Table` wrapper). (Screenshots from that pass were superseded by a
  later, cleaner desktop-only set captured for public release -- see below -- and were not kept;
  the accessibility/responsive findings above stand independently of them.)

## RP-5: end-to-end demo with a genuinely rejected challenger

- [x] **Reproducible full pipeline** -- `docs/END_TO_END_DEMO.md`: a real CLI-only run of
  Scout/paper-trading → Critic → Researcher → Validator → an attempted promotion, on a seed=11,
  900-session synthetic dataset. Critic found 5 real findings; Researcher proposed two real
  candidates. The Validator genuinely rejected one (`target_weight -> 0.08`, failed gate
  `min_stressed_excess_return_pct`, observed -0.51%) and found the other inconclusive -- no
  calibration search was run to arrange this outcome, and no `PASSED` trial was fabricated.
- [x] **Genuinely refused promotion attempt** -- `shadow start` against the rejected trial
  returns `CONFLICT: trial <id> has no PASSED verdict` (exit 2): the real refusal path, not a
  staged error message. `promotion current`/`promotion history` confirm no promotion has ever
  been approved.
- [x] **Screenshots for the launch video** -- `docs/screenshots/rp2-rp5-release/`: 7 clean
  desktop screenshots captured fresh in one session against one consistent paper run, for the
  public README/GitHub and the future Skydive launch video -- onboarding, Command Centre (with
  Agent Activity), Market Scout, Portfolio & Risk, Trade Journal, Research Lab (the rejected
  trial's full gate table), and Approval Centre's honest "no promotion" state.

## Known limitations (RP-2/RP-5)

- **No screen recordings, only screenshots.** The founder's instruction asked for screenshots
  *and* screen recordings suitable for the launch video. This session produced only static
  screenshots (`docs/screenshots/rp2-rp5-release/`); no tool available in this session can
  capture video. A recording would need a separate pass with screen-capture tooling outside this
  CLI/browser-automation setup.
- **Trial ids in `docs/END_TO_END_DEMO.md` are not literally reproducible.** The paper-run id,
  NAV/cash/drawdown, Critic findings, Researcher candidates and Validator verdicts all reproduce
  exactly for the documented seed and parameters -- but each trial's UUID is freshly generated
  per run, confirmed by running the whole script twice. The doc states this and shows how to look
  up the current ids.
- **`useTheme`'s shared-store fix has UI-level verification only.** The bug (topbar and Settings
  theme controls silently diverging) was found and fixed live in the browser and confirmed with a
  manual re-test, but no new automated regression test was added for the specific "change it in
  Settings, check the topbar without navigating" scenario. The existing `App.test.tsx` and
  `Onboarding.test.tsx` suites continue to pass (27/27) and were not written to exercise this.
- **Dark theme's other tokens were not individually audited beyond `axe-core`'s pass/fail.**
  Only `--text-faint` failed contrast; the rest of the dark palette was accepted on `axe-core`
  reporting zero violations across all 7 tabs, not a manual token-by-token review.

## Still open before any public release

- An explicit founder go-ahead to publish, per the roadmap's sequencing diagram -- never inferred
  from RP-3/RP-4/RP-2/RP-5 passing their own acceptance criteria.
