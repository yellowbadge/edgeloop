# EdgeLoop engineering rules

**Start every session by reading [docs/SESSION_HANDOFF.md](docs/SESSION_HANDOFF.md).**

Current phase: **M4 in verification (synthetic-data-only self-improving research and validation
loop, built 2026-12-23)**. The rule-based strategy remains champion; nothing here promotes or
activates a candidate -- `approved_by` is never set. Do not start M5 until the founder accepts M4;
then one milestone at a time, stopping for acceptance.

## Invariants
1. Research and paper trading only. No order endpoints, order-capable credentials or live execution.
2. Every order path passes the independent risk gate. Agents and candidates cannot change risk limits, validators or gates.
3. Decisions use only data with `available_at <= cutoff`. Never fill at the same close. Never fill missing data with zero.
4. Ledger and audit are append-only. Money is integer paise.
5. Only a human approves a promotion, bound to exact hashes. No auto-promotion.
6. Data rights are deny-by-default. External integrations stay off unless separately approved.
7. No secrets in code, DB, logs, tests or chat.
8. **AI development sessions must not read or print restricted provider data** (that sends it to a third party). Use synthetic data.
9. Report only commands actually run, with real results.

## Standing limits (until the founder changes them)
- Synthetic data only. No Upstox credentials or downloads, NSE MCP, broker connection, market orders, capital deployment, real-data ML training, runtime Claude API or self-modifying strategy.
- Never fill in `approved_by` in a risk policy or gates file. That is the founder's act. `paper-v1.proposed.yaml` and the evaluation protocol are **not approved**.
- Never loosen a threshold after seeing a test result.
- Commit only verified work, in small local commits. **Do not push, publish or add a remote** unless the founder asks.
- Do not restart the project. EdgeCore at `~/Documents/Projects/EdgeCore` is reference only; do not modify it or copy its code (ownership unconfirmed).
- Keep data, databases and credentials out of Git and synced folders.
- Keep approved decisions and proposals clearly distinguished in documents and replies.

## Boundaries
`data → features → scout → signals → risk → execution → portfolio → journal`; `learning → validation → registry → experiments`; `critic → researcher` (read-only toward risk, execution, paper and orchestration). API and CLI are thin adapters over one set of services. Import direction is tested in `tests/security/test_boundaries.py`. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Commands
`uv sync --frozen`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run python scripts/reproducibility_check.py`, `npm --prefix frontend test`, `npm --prefix frontend run build`.

## Keeping state
[TASKS.md](TASKS.md), [docs/DECISIONS.md](docs/DECISIONS.md), [BUGS.md](BUGS.md). Update them, CHANGELOG and the session handoff with meaningful changes. Every bug fix needs a regression test.
