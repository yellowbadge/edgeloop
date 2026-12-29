# RP-4 security, dependency and licensing audit (2026-12-29)

Scope: M6-05 (dependency/secret audit) and the audit half of RP-4 (D-12's gate on a public git
remote). Code-ownership confirmation and the Apache-2.0 text's final sign-off (D-11) are a
separate, explicit founder act and are **not** claimed as resolved by this document -- see
"Code ownership" below.

## Secrets: tracked files and full git history

- `git ls-files` scanned for secret-shaped assignments (API keys, tokens, passwords, private-key
  headers). Every match was documentation prose (the session-token mechanism, the Upstox console
  revoke instruction, `.env.example`'s commented-out placeholders) or source code implementing the
  session-token mechanism itself -- never a real secret value.
- `git log --all --diff-filter=A --name-only` across all 40 commits: no `.env`, `.db`, `.sqlite`,
  `.pem`, `.key`, `id_rsa` or anything named `secret`/`credential` was ever added.
- `git log --all -p` scanned for `key`/`secret`/`token` assigned to a long (16+ char) literal
  value anywhere in any diff, ever added or removed: no match.
- `.gitignore` already excludes `.env*` (except `.env.example`), `*.db`/`*.sqlite*`/`*.parquet`,
  `/data/`, `/exports/`, `/logs/`, and `.claude/settings.local.json`.

**Result: clean.** No real secret, token, or credential has ever been committed.

## Dependency vulnerabilities

Backend, via `pip-audit` run inside the project's actual Python 3.12 / `uv`-managed environment
(not the system Python, which initially gave a misleading result against unrelated packages):

| Package | Version | Advisory | Fix available | Disposition |
|---|---|---|---|---|
| `lightgbm` | 4.7.0 | CVE-2026-92786 (out-of-bounds write parsing a crafted text model file during SHAP prediction) | None published yet | **Accepted, tracked.** EdgeLoop only ever loads LightGBM models it trained itself, locally, from its own research loop (`trader.orchestration.learning_loop`) -- never a model file from an external or untrusted source. The attack requires loading an attacker-crafted model file, which is not a path EdgeLoop exposes. Re-check when a fixed `lightgbm` release exists. |

Frontend, via `npm audit` (production and dev dependencies, 3 runtime packages -- `react`,
`react-dom`, `scheduler`, all MIT): **0 vulnerabilities found.**

## Licensing

Backend, via `pip-licenses` across the full resolved dependency closure (52 packages): every
license is Apache-2.0, BSD (2- or 3-clause), MIT, ISC, PSF-2.0, or MPL-2.0 (file-level weak
copyleft, safe to combine with permissively-licensed code). One package (`scipy`, a transitive
dependency of `scikit-learn`) bundles a dynamically-linked LGPL-2.1 component (`libquadmath`)
inside its own wheel per its own standard distribution practice; `scipy` itself is BSD-licensed
and this does not place EdgeLoop's own code, or `scikit-learn`, under LGPL. **No GPL or AGPL
dependency anywhere in the closure.**

Frontend, via `license-checker` (production dependencies): `react`, `react-dom`, `scheduler` --
all MIT. `frontend/package.json` lacked a `license` field (it only had `"private": true"`); it now
declares `Apache-2.0` to match `LICENSE`/`NOTICE` for the repository's own source.

**Result: clean.** Nothing in the dependency closure conflicts with distributing EdgeLoop's own
code under Apache-2.0; `NOTICE`'s existing statement that the license "grants no rights over
EdgeCore, over any third-party market data, or over third-party dependencies, which keep their
own licences" (D-11) remains accurate and unchanged.

## Code ownership

`git log --format='%an <%ae>'` across all 40 commits returns a single, consistent author --
nothing to reconcile. This audit does **not** itself confirm code ownership in the sense
`CONTRIBUTING.md` and decision D-11 mean: that confirmation (that every line in the repository is
the founder's own work or work the founder holds rights to, with no unattributed third-party code
pasted in) is an explicit human act outside the scope of an automated scan.

**Addendum, 2026-12-29 (same day, later):** the founder has since made that explicit act --
confirming no third-party project code has been reused anywhere in EdgeLoop and approving
Apache-2.0 licensing for EdgeLoop's own code. See `docs/DECISIONS.md` (D-11). This audit's own
`git log` finding above (a single, consistent author) is unchanged and was not the basis for that
confirmation; the founder's statement is. D-12 (the git remote) and publication itself remain
separate, still-open founder decisions, as `CONTRIBUTING.md` states.

## What this audit does not cover

- It did not and could not inspect the git history of the stale `~/Desktop/EdgeLoop` directory
  (never the real repository -- see `SESSION_HANDOFF.md`) or any other copy outside
  `~/code/edgeloop`.
- `EdgeCore` at `~/Documents/Projects/EdgeCore` is reference-only and was not touched or scanned;
  `NOTICE` already excludes it from this repository's license.
- No static application-security scan (SAST) of EdgeLoop's own source was run as part of this
  pass; `ruff`/`mypy` (clean, 81 files) and the existing `tests/security/` suite are the closest
  equivalents already in place.

## Recheck before public-release preparation (2026-12-29)

Rerun to confirm nothing had regressed since the pass above, ahead of preparing the v0.1.0
candidate for GitHub.

- **Dependency vulnerabilities, backend.** A first `uv run pip-audit` call returned unrelated
  findings (`pillow`, `pip`, `setuptools`, and an unresolvable `financeos` package) that do not
  appear anywhere in EdgeLoop's own `pyproject.toml` or `uv.lock` -- `uv run <tool>` for a tool
  not declared as a project dependency provisions its own ephemeral environment, and that one
  evidently picked up unrelated packages from elsewhere on this machine, not EdgeLoop's resolved
  dependencies. Rerun correctly, scoped to exactly EdgeLoop's own locked dependency list (`uv
  export --no-dev` piped to `pip-audit -r ... --no-deps`): **one finding, unchanged from the pass
  above** -- `lightgbm` 4.7.0, `CVE-2026-92786`, still no fix published, still accepted on the
  same basis (EdgeLoop only ever loads a model it trained itself).
- **Dependency vulnerabilities, frontend.** `npm audit`: 0 vulnerabilities, unchanged.
- **Licensing, backend.** `pip-licenses` against the actual project venv: every package Apache-
  2.0/BSD/MIT/ISC/PSF-2.0/MPL-2.0, same `scipy`-bundled LGPL-2.1 `libquadmath` (dynamically
  linked, scipy's own standard practice, does not place scipy or EdgeLoop under LGPL) as before.
  No GPL or AGPL dependency. Unchanged from the pass above.
- **Licensing, frontend.** `license-checker --production`: `react`/`react-dom`/`scheduler`, all
  MIT, plus `edgeloop-frontend` itself reported `UNLICENSED` -- a tooling artifact of scanning a
  `"private": true` package, not a real finding; `frontend/package.json`'s own `"license":
  "Apache-2.0"` field (set in the pass above) is unchanged and still matches `LICENSE`/`NOTICE`.
- **Conclusion: nothing here blocks release.** The one backend finding is the same
  previously-triaged, still-accepted item; nothing new appeared on either side.
