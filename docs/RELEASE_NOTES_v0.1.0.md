# EdgeLoop v0.1.0 — Research Preview

**Trade. Learn. Validate. Evolve.**

The first public preview of EdgeLoop: a local-first research and paper-trading terminal for
Indian cash equities, built around a strict rule — a strategy only ever changes on evidence a
human can inspect, never automatically.

This is a research preview on **synthetic data only**. There is no broker connection, no
order-capable credential, and no claim that anything here would be profitable against real
markets.

## Highlights

- **A full risk-gated paper-trading loop.** A rule-based momentum strategy trades against
  synthetic market data through the same risk gate, execution path, and append-only ledger a
  real engine would use — nothing here can place a real order, and every order path passes an
  independent risk check that research code cannot modify.
- **A self-improving research loop with a hard boundary.** Critic reviews the trading journal and
  writes structured findings (observations, not hypotheses). Researcher turns findings into
  small, bounded candidate changes — one configuration field, one new value, never generated
  code. The Validator re-runs each candidate through the real, risk-gated engine on a held-out
  window, applies Holm's multiple-testing correction across the whole family, and reaches a
  verdict: `PASSED`, `REJECTED`, or `INCONCLUSIVE`. Critic, Researcher and the Validator cannot
  import the risk gate, execution engine, or ledger — enforced by a dedicated boundary test
  suite, not a convention.
- **Promotion is human-gated, always.** A `PASSED` verdict is a recorded claim, bound to exact
  hashes — never an action. Only a human approves a promotion, by hand. No trial has ever reached
  a genuine `PASSED` verdict in this codebase's own history; every real run has reached
  `REJECTED` or `INCONCLUSIVE`, and this release does not change that.
- **A 7-tab research terminal UI**, served locally by FastAPI and built with React: Command
  Centre, Market Scout, Portfolio & Risk, Trade Journal, Research Lab, Approval Centre, and
  Settings. First-run onboarding, a live Agent Activity feed, and a full `axe-core` accessibility
  pass (zero violations across all 7 tabs, both light and dark theme).
- **A reproducible end-to-end demo**
  ([docs/END_TO_END_DEMO.md](END_TO_END_DEMO.md)) showing the whole loop on real synthetic data,
  ending in a genuinely rejected challenger and a genuinely refused promotion attempt — no
  calibration search, no fabricated pass.
- **Operationally real, not just demoed.** `edgeloop start`/`status`/`stop` with a real PID+port
  lock and graceful shutdown; `backup`/`restore` using SQLite's own online backup API; an
  append-only, hash-chained audit log you can verify yourself with `edgeloop audit`.

## What this release is not

- Not connected to any broker, and not capable of placing a real order anywhere in the codebase.
- Not evidence of real-market profitability — every number in this preview comes from a
  synthetic market simulator.
- Not multi-user, and not yet integrated with real market data (see
  [docs/DECISIONS.md](DECISIONS.md) for the specific open decisions behind that).

## Known issues

- **`lightgbm` 4.7.0, CVE-2026-92786** (out-of-bounds write parsing a crafted model file during
  SHAP prediction), no fixed release published yet. EdgeLoop only ever loads LightGBM models it
  trained itself, locally, from its own research loop — never a model file from an external or
  untrusted source — so the vulnerable path is not exposed here. Accepted and tracked; this is
  the one known dependency finding in this release, not a claim that none exist.

## Licensing

EdgeLoop's own source in this repository is Apache-2.0 (see [LICENSE](../LICENSE) and
[NOTICE](../NOTICE)). The founder has confirmed no third-party project code was reused anywhere
in EdgeLoop (decision D-11, [docs/DECISIONS.md](DECISIONS.md)). This licence covers EdgeLoop's
own code only — not third-party market data or dependencies, which keep their own licences.

## Install

```bash
git clone https://github.com/yellowbadge/edgeloop.git
cd edgeloop
uv sync --frozen
npm --prefix frontend ci --ignore-scripts && npm --prefix frontend run build
uv run edgeloop paper demo
uv run edgeloop start
```

See [README.md](../README.md) for the full quickstart, command reference, and limitations.

## What's next

Real-market data integration, a broader experiment surface, and the shadow/promotion workflow's
remaining steps are all still open, tracked founder decisions — see
[docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md](V0_1_RESEARCH_PREVIEW_ROADMAP.md) and
[TASKS.md](../TASKS.md).

---

*Published as a clean source snapshot of the development team's internal repository, from
initial specification through this preview.*
