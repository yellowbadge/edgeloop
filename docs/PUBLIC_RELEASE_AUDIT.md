# Public release audit: files and git history (2026-12-29)

Scope: everything the repository would publish to `yellowbadge/edgeloop` if D-12 and publication
are approved -- every tracked file, as it stands, and the full git history (44 commits, through
this audit's own point in time). This is separate from `docs/SECURITY_AUDIT_RP4.md`'s dependency
vulnerability/licensing audit, which this document does not repeat.

**Result: clean, with one recommendation (see "Private session record" below) and two disclosed,
accepted items the founder should see named explicitly rather than left implicit.**

## Secrets and credentials

- `git ls-files` plus a secret-shaped grep (API keys, tokens, passwords, private-key headers,
  AWS/GitHub token formats) across every tracked file: no match beyond the session-token
  mechanism itself (`secrets.token_urlsafe(32)`, a one-time per-process local value, never a real
  secret) and test fixtures using the literal placeholder string `"secret-test-token"`.
- `git log --all -p` scanned the same way across the full 44-commit history (2 commits added
  since the prior 40-commit pass, both re-scanned here): clean. No `.pem`, `.key`, `id_rsa`, or
  anything named `secret`/`credential` was ever added.
- No real `.env` file is tracked; `.env.example` is a template with no real value, and `.gitignore`
  blocks `.env`/`.env.*` everywhere in the tree.
- `.github/workflows/ci.yml` and `.claude/launch.json` (the only tracked files under `.github`/
  `.claude`) are both plain, harmless configuration -- no secret, no machine-specific path.

## Personal data

- No email address appears in any tracked file (scanned with an email-shaped pattern across the
  working tree). The one personal detail that does appear anywhere in the published artifact is
  the founder's own name and email in every commit's author metadata (`git log` -- a single,
  consistent author throughout). This is ordinary for a public git repository and is not hidden
  by publishing it, but it is the founder's own information to decide on, not something to
  silently carry forward: **flagged for the founder's attention, not altered.**
- `NOTICE` has no explicit "Copyright `<year>` `<name>`" line. Adding one is conventional but
  optional for Apache-2.0; doing so would use the founder's name in a new, public-facing file.
  **Left as-is, pending the founder's preference**, rather than adding a name unasked.

## Machine-specific paths

- No tracked file contains an absolute path under `/Users/...` or any other local-machine path
  (scanned directly). `README.md`'s only paths are repository-relative or explicitly-described
  user directories (e.g. "a folder outside git and synced folders"), not this machine's own.

## Private session records

- **`docs/SESSION_HANDOFF.md` (1,273 lines) is an internal development-continuity document** --
  written for "continuing EdgeLoop in Claude Code for VS Code," narrating founder/assistant
  back-and-forth, correction cycles, and session-to-session state in a style aimed at whoever
  picks up the next coding session, not at an external reader. It contains no secret or personal
  data, but it is a different kind of document from the rest of `docs/` (which are specs,
  architecture, and milestone-acceptance records written to stand alone). **Recommendation: leave
  it out of the public export, or move it to a path `.gitignore` excludes from any future public
  branch** (e.g. keep it only on the private history this session is told to preserve intact).
  Not edited or removed here, per the standing instruction to leave previously-denied
  documentation edits untouched -- this is a publication-scope recommendation, not an edit.
- `docs/M0_HANDOFF.md` (35 lines) and `docs/M5_03_READINESS.md` (153 lines) are shorter,
  milestone-acceptance-style summaries, closer in kind to `docs/M1_REPORT.md`/`M2_REPORT.md` than
  to `SESSION_HANDOFF.md`; no recommendation to exclude them.
- `BUGS.md`, `TASKS.md`, and `CHANGELOG.md` are large (`BUGS.md` and `CHANGELOG.md` are tens of
  thousands of lines) but are conventional engineering records (defect log, task tracker, change
  history) rather than session narrative; CLAUDE.md itself directs maintaining them. No
  recommendation to exclude them, though their size and level of internal detail is worth the
  founder's own look before publication.

## Databases, market data, and other unapproved assets

- No tracked file matches a database extension (`.db`, `.sqlite`, `.sqlite3`); `.gitignore`
  blocks these plus `.parquet`, `/data/`, `/exports/`, `/logs/` everywhere.
- No tracked file name matches a real-market-data naming pattern (NSE/BSE bhavcopy, Upstox
  exports, etc.) and the codebase's own `SyntheticProvider` is the only data source this session
  exercised.
- Every tracked binary asset is a `.png` screenshot taken this session or the prior one
  (`docs/screenshots/`); no font, stock photo, or other third-party visual asset is tracked.
- `tests/regression/test_edgecore_defects.py` is original EdgeLoop test code written against
  EdgeLoop's own functions, motivated by (not copied from) defects documented in EdgeCore's own
  `BUGS.md`; no EdgeCore source file exists anywhere in this repository (confirmed by filename
  search across the whole tree).

## Recommendation

No blocker. A clean public export does not require history rewriting or a new orphan branch --
the one recommendation above is a single file to leave out of (or relocate before) publication,
not a reason to alter git history, which the founder's instruction says to keep intact.
