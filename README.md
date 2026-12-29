# EdgeLoop

### Trade. Learn. Validate. Evolve.

A local-first research and paper-trading terminal for Indian cash equities that has to show
evidence before it is allowed to change its own strategy.

> **v0.1.0 Research Preview.** Risk-gated paper trading, a self-improving research loop, and a
> read-only research terminal UI — all on **synthetic data only**. There is no broker connection,
> no order-capable credential, and no claim of real-market profitability anywhere in this build.
> A strategy change is only ever a recorded verdict until a human approves it, by hand, bound to
> exact hashes. See [the roadmap](docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md) for what is and isn't
> built yet.

![Command Centre](docs/screenshots/rp2-rp5-release/02-command-centre.png)

More screenshots: [Market Scout](docs/screenshots/rp2-rp5-release/03-market-scout.png) ·
[Portfolio & Risk](docs/screenshots/rp2-rp5-release/04-portfolio-risk.png) ·
[Trade Journal](docs/screenshots/rp2-rp5-release/05-trade-journal.png) ·
[Research Lab](docs/screenshots/rp2-rp5-release/06-research-lab-rejected-trial.png) ·
[Approval Centre](docs/screenshots/rp2-rp5-release/07-approval-centre-no-promotion.png)

## What this is

EdgeLoop runs a rule-based trading strategy against synthetic market data inside a risk-gated
paper-trading engine, the same way a real engine would run it — just with nothing real on the
other end of an order. Alongside that, a second loop watches the first one trade, looks for
patterns in what it got right and wrong, proposes small, bounded changes to try, and tests each
one the same way a real evaluation would: out-of-sample, stress-tested, and corrected for the
fact that trying twenty things and reporting the best one isn't evidence of anything. Nothing
from that second loop can touch the first one's risk limits, execution path, or ledger — and
nothing it produces becomes active on its own. A verdict is just a verdict until a human looks at
the exact hashes involved and signs off.

That's the whole idea: an engine that can get better over time, but only ever by evidence a
human can inspect, never by quietly promoting itself.

## The workflow: Scout → Critic → Researcher → Validator

```
  Market data (synthetic)
        │
        ▼
     Scout ──▶ risk gate ──▶ paper trading (the actual, running strategy)
        │                         │
        │                         ▼
        │                 Trade Journal (append-only, what actually happened)
        │                         │
        ▼                         ▼
     Critic  ◀────────────────────┘      reviews the journal, writes structured findings
        │                                (no hypothesis, no code — just observations)
        ▼
    Researcher                            turns findings into small, bounded candidate
        │                                 changes (one field, one new value — never code)
        ▼
    Validator                             re-runs each candidate through the real,
        │                                 risk-gated engine on a held-out window, applies
        │                                 Holm's correction across the whole family, and
        ▼                                 reaches PASSED / REJECTED / INCONCLUSIVE
  a recorded verdict
        │
        ▼
  (only a human, by hand, approves a PASSED verdict for promotion — never automatic)
```

Every stage after Scout is **read-only toward the trading path**: Critic, Researcher and the
Validator cannot import the risk gate, the execution engine, the ledger, or change a risk policy
— that boundary is enforced by a dedicated test suite, not a convention. A `PASSED` verdict is
not a promotion; it's a recorded, hash-bound claim that a human can later choose to act on.

**[docs/END_TO_END_DEMO.md](docs/END_TO_END_DEMO.md)** walks this whole loop on real synthetic
data end to end, including a genuinely **rejected** challenger and a genuinely **refused**
promotion attempt — no calibration search, no fabricated pass.

## Architecture

```
data → features → scout → signals → risk → execution → portfolio → journal
learning → validation → registry → experiments
critic → researcher   (read-only toward risk, execution, paper and orchestration)
```

One SQLite database (WAL mode), one process tree, no external services. A FastAPI server exposes
read-only routes plus the handful of actions the UI needs; the React frontend is a thin, 7-tab
client over those routes. The CLI and the API are both thin adapters over the same service layer
— nothing is implemented twice. Money is integer paise throughout; the ledger and the audit log
are append-only. Full detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Install and quickstart

Needs [`uv`](https://docs.astral.sh/uv/) and Node 20+.

```bash
git clone https://github.com/yellowbadge/edgeloop.git
cd edgeloop
uv sync --frozen
npm --prefix frontend ci --ignore-scripts && npm --prefix frontend run build
```

Generate a synthetic dataset and start a paper run against it:

```bash
uv run edgeloop paper demo
```

Browse it:

```bash
uv run edgeloop start
```

`start` listens on `127.0.0.1` only and opens an address containing a one-time session token
(`Ctrl-C`, or `edgeloop stop` from another terminal, to stop it). If no browser opens, use the
address it prints. Data goes to `~/Library/Application Support/EdgeLoop` by default; override
with `--data-dir <folder outside git and synced folders>`. A second `start` against the same data
directory, or a second process on the same port, is refused with a clear error rather than
silently contending for the database.

For the fuller research-loop walkthrough (Critic findings, a Researcher-proposed candidate, a
real Validator verdict, and a refused promotion attempt), see
[docs/END_TO_END_DEMO.md](docs/END_TO_END_DEMO.md).

### Commands

| Command | Purpose |
|---|---|
| `edgeloop data generate \| import <dir> \| list \| validate <id>` | Datasets |
| `edgeloop paper demo \| create <snapshot> \| advance <run> \| show <run>` | Paper runs |
| `edgeloop paper journal <run> --query "..." \| reconcile <run>` | Journal and book check |
| `edgeloop paper risk [pause\|resume\|halt\|reset] --reason "..."` | Risk state |
| `edgeloop paper confirm <order> \| cancel <order> --reason "..."` | Pending orders |
| `edgeloop research generation-run \| generation-evaluate` | Run Critic/Researcher/Validator on a paper run |
| `edgeloop shadow start <trial>` | Replay a `PASSED` trial's champion/challenger (refuses anything else) |
| `edgeloop replay run <snapshot> \| list \| show <run> \| export <run> <file>` | Historical replays (no risk gate) |
| `edgeloop promotion current \| history` | The active champion (if any) and the full approval history |
| `edgeloop audit` | Verify the append-only audit chain |
| `edgeloop status \| stop` | Check or gracefully stop a running server from another terminal |
| `edgeloop backup <dir> \| restore <backup-dir> [--force]` | Back up (safe while running) or restore the data directory |

Imports need `rights.json` beside `calendar`, `instruments` and `bars` files — EdgeLoop's data
rights are deny-by-default. Imported data can be validated but **not simulated** while charge
accuracy against it is unverified.

### Checks

```bash
uv run ruff check . && uv run mypy && uv run pytest && uv run python scripts/reproducibility_check.py && npm --prefix frontend test
```

## Limitations

- **Synthetic data only.** Every result in this preview — NAV, drawdown, every Critic finding,
  every Validator verdict — comes from a synthetic market simulator, not real market history.
  It demonstrates mechanics and evidentiary process, not trading edge.
- **No claim of profitability, live or otherwise.** Nothing in this repository has ever traded a
  real order, and nothing here is evidence that it would be profitable if it did.
- **Every promotion is human-gated.** No trial has ever reached a genuine `PASSED` verdict in
  this codebase's own test history (every real run through the loop has reached `REJECTED` or
  `INCONCLUSIVE`); even if one did, promotion requires an explicit, out-of-band human approval
  bound to exact hashes — there is no automatic path from a verdict to a running strategy.
  See [docs/END_TO_END_DEMO.md](docs/END_TO_END_DEMO.md) for a real example of a verdict and a
  refused promotion attempt.
- **Charges are not reconciled against a real contract note.** Statutory charges follow dated,
  documented schedules, but have not been checked against a live broker's actual bill.
- **Single local user, no real-data integration yet.** Real-market data ingestion, a broker
  connection, and multi-user support are explicitly out of scope for this preview; see
  [docs/DECISIONS.md](docs/DECISIONS.md) for the specific open and closed decisions behind that.
- **Known dependency advisory, accepted.** `lightgbm` 4.7.0 carries CVE-2026-92786 (an
  out-of-bounds write when parsing a crafted model file during SHAP prediction), with no fixed
  release published yet. EdgeLoop only ever loads LightGBM models it trained itself, locally,
  from its own research loop — never a model file from an external or untrusted source — so the
  vulnerable path is not exposed here. This is not a claim that EdgeLoop has no vulnerabilities;
  it is the one known, tracked finding as of this release, re-checked each release until a fixed
  `lightgbm` is available.

## License

Apache-2.0 for EdgeLoop's own source in this repository — see [LICENSE](LICENSE) and
[NOTICE](NOTICE). It covers EdgeLoop's own code only, not third-party market data or
dependencies, which keep their own licences.

## Documentation

[Research preview roadmap](docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md) · [Release checklist](docs/RELEASE_CHECKLIST.md) · [End-to-end demo](docs/END_TO_END_DEMO.md) · [Security audit](docs/SECURITY_AUDIT_RP4.md) · [Synthetic demo](docs/SYNTHETIC_DEMO.md) · [M2 report](docs/M2_REPORT.md) · [M1 acceptance](docs/M1_ACCEPTANCE.md) · [Risk policy](docs/RISK_POLICY.md) · [Risk proposal](docs/RISK_POLICY_PROPOSAL.md) · [Evaluation protocol](docs/EVALUATION_PROTOCOL.md) · [Decisions](docs/DECISIONS.md) · [Architecture](docs/ARCHITECTURE.md) · [Schema](docs/DATABASE_SCHEMA.md) · [TRD](docs/TRD.md) · [PRD](docs/PRD.md) · [App flow](docs/APP_FLOW.md) · [Frontend](docs/FRONTEND_ARCHITECTURE.md) · [Design system](docs/DESIGN_SYSTEM.md) · [Tests](docs/TEST_PLAN.md) · [Data coverage](docs/DATA_COVERAGE_COST.md) · [Data sources](docs/DATA_SOURCES.md) · [Data rights](docs/DATA_RIGHTS.md) · [Runbook](docs/RUNBOOK.md) · [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Tasks](TASKS.md) · [Bugs](BUGS.md)
