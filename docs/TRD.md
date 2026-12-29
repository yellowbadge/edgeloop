# Technical Requirements

> **M2 status:** built: data, rights, ledger, features, baseline, replay, risk gate, paper engine, CLI, session-protected API, four-view UI. Not yet: DuckDB, SciPy, background job workers or SSE, launcher `status`/`stop`.
>
> **M3 status (synthetic-only, founder-approved):** built: `trader.learning` (point-in-time labels, chronological/purged/embargoed splits, no-skill/rule-based/Ridge/LightGBM-quantile forecasters, calibration diagnostics) and `trader.registry` (append-only `model_versions`, migration `0003`, never-pickle artifact serialization with hash verification on load); `research report` CLI command and read-only `GET /api/v1/research/models`.
>
> **M4 status (synthetic-only, awaiting founder acceptance):** built: `trader.critic` (deterministic trade review), `trader.researcher` (bounded hypothesis generator), `trader.experiments` (holdout/experiment registry, migration `0004`, moved up from the original M5 plan), `trader.orchestration.{backtest,learning_loop}` (two-phase: register+backtest, then Holm-adjust and judge the whole generation via the pre-existing `trader.validation.gates`); `research generation-run`/`generation-evaluate` CLI commands, read-only `GET /api/v1/research/{findings,generations,experiments}`, and a fifth read-only Research Lab frontend tab. Not yet: D-08 activation on the real (non-test-fixture) gates file, any shadow run, approval workflow or promotion — all M5.

Status: M2, M3 and M4 built on synthetic data only; M5 not started. Versions and licences below reflect what is actually installed (`uv.lock`); scikit-learn and LightGBM were added in M3.

## 1. Stack
| Area | Choice | Note |
|---|---|---|
| Language | Python 3.12 (3.12.13 present), uv | Lockfile committed |
| Tabular | Polars; NumPy; SciPy | One dataframe library |
| ML | scikit-learn (ridge) first, then LightGBM | LightGBM needs `libomp` on macOS |
| Contracts | Pydantic v2 | All boundaries |
| Storage | SQLite (WAL) + SQLAlchemy + Alembic; Parquet + DuckDB | |
| API | FastAPI + uvicorn | Serves built UI, same origin |
| UI | React, TypeScript, Vite; TanStack Query and Table; Radix primitives; charting by Lightweight Charts or Recharts | Licence review before choosing; Lightweight Charts has attribution terms |
| Client types | Generated from OpenAPI | CI fails on drift |
| CLI | Typer | |
| Quality | pytest, Hypothesis, Ruff, mypy strict, Vitest, Playwright, axe | GitHub Actions |
| Node | Current LTS | Installed 25.9 is not an LTS line |

Deferred: CVXPY optimiser (v1 uses deterministic rank-and-cap sizing, which is explainable), queues, vector stores, GPUs.

## 2. Module boundaries (`src/trader/`)
`data → features → scout → signals → risk → execution → portfolio → journal`; `learning → validation → registry → experiments`; `critic → researcher`; `orchestration`, `api`, `cli` on top. `learning`/`registry` (M3) and `experiments` (M4, sibling to `registry`) are pure storage/arithmetic layers; `critic` and `researcher` (M4) sit above `paper`/`journal` but below `orchestration`. Enforced by `tests/security/test_boundaries.py`: the general layer rule (a lower-layer package cannot import a higher one); a dedicated test that `learning`/`registry` never import `risk`, `execution`, `paper`, `orchestration`, `signals` or `scout` (M3); and four M4 tests, that `experiments` is subject to the same restriction plus never importing `critic`/`researcher`, that `critic` additionally never imports `risk`, `execution` or `orchestration`, that `researcher` additionally never imports `risk`, `execution`, `paper` or `orchestration`, and that `validation.metrics` never imports `risk`, `execution`, `paper`, `orchestration` or `db` — so none of this can reach order execution, risk policy or an active strategy.

## 3. Time and money
- Store UTC; display Asia/Kolkata. Every record has `event_time` and `available_at`; a decision uses only `available_at <= cutoff`. Missing `available_at` means unusable.
- Decision cutoff is after the completed daily candle; earliest fill is the next eligible session's open.
- Money: integer paise. Quantities: integer shares. Fee rates: decimal strings computed with `Decimal`; rounding rule recorded per fee line (half-up to paisa by default).
- Slippage changes the fill price; fees are separate ledger lines.

## 4. Determinism
Explicit seed stored per run; ties broken by `instrument_id`; sells before buys, then by rank; stable sorts; LightGBM `deterministic=true`, fixed threads. Money reproduces exactly, floating metrics within 1e-9 on one machine; cross-machine tolerance is measured, not assumed.

## 5. Jobs
SQLite `jobs` table; a supervisor leases work to subprocesses (default concurrency 2). States `queued → leased → running → succeeded | failed | cancelled`. Heartbeat and lease expiry recover crashes. Cancellation is cooperative at stage boundaries. Outputs go to a temp directory and are atomically renamed, then committed; partial output is never visible. Retry creates a new attempt.

## 6. API (v1, `/api/v1`)
**Built (M2):** every route except `health` needs `x-edgeloop-token`. Reads: `datasets`, `runs/...`
(research), `paper/status`, `paper/runs[/{id}]`, `paper/runs/{id}/{scout,portfolio,journal,reconcile}`,
`paper/decisions/{id}`. Changes: `POST paper/runs`, `paper/runs/{id}/advance` (1–500 sessions,
synchronous, each committed), `paper/risk/{pause,resume,halt,reset}`, `paper/orders/{id}/{confirm,cancel}`.
Changes with a foreign `Origin` are refused.

**Built (M3):** `GET /api/v1/research/models` — read-only, lists registered model versions (never
`artifact_text`), optionally filtered by `dataset_snapshot_id`. Fitting and registering a model
(`run_diagnostics`, which has side effects) is CLI-only (`edgeloop research report <snapshot>`), not
exposed over the API — the same split already used for `replay run`, so every GET route stays free of
side effects and only non-GET routes need the Origin check.

**Built (M4):** `GET /api/v1/research/findings` (optional `paper_run_id` filter), `GET
/api/v1/research/generations` (lists `generation_id`s), `GET /api/v1/research/experiments` (optional
`generation_id` filter) — all read-only, same split: registering and backtesting a generation
(`edgeloop research generation-run`) and judging it (`generation-evaluate`) are CLI-only.

The table below is the M0 target.
| Area | Endpoints |
|---|---|
| Health/session | `GET /health`, `POST /session` |
| Data | `GET /providers`, `GET /datasets`, `GET /datasets/{id}`, `POST /imports` |
| Scout/signals | `POST /scout-runs`, `GET /scout-runs/{id}`, `GET /runs/{id}/signals` |
| Portfolio/risk | `GET /portfolio`, `GET /risk/status`, `POST /risk/pause`, `POST /risk/halt`, `POST /risk/reset` |
| Journal | `GET /journal`, `GET /journal/{decision_id}` |
| Experiments | `POST /experiments`, `POST /experiments/{id}/register`, `POST /experiments/{id}/evaluate`, `GET /experiments/{id}` |
| Registry | `GET /strategies`, `GET /strategy-versions/{id}`, `POST /approvals`, `POST /rollbacks` |
| Jobs | `GET /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `GET /events` (SSE) |

- Errors: `{code, message, context, correlation_id}`; 409 for stale hashes, state or version conflicts; 422 validation; 423 while HALTED.
- Lists: cursor pagination (`cursor`, `limit` ≤ 200).
- Mutations: `Idempotency-Key` header; same key with different body → 409.
- Actor: every mutation records `actor` (`human:<local name>`, `system:<service>`). Approval endpoints accept only a human session, never a job or agent context. There is no order endpoint.

Example approval body:
```json
{"experiment_id":"…","candidate_hash":"…","report_hash":"…","risk_policy_hash":"…",
 "decision":"approve","reason":"…","confirm_text":"first 8 chars of candidate_hash"}
```

## 7. Launcher and CLI
**Built (M3):** `edgeloop research report <snapshot> [--seed N]` — fits all four forecaster kinds on the chronological train split, scores them on the locked test split, registers each in `model_versions`, and prints per-model diagnostics (rank IC, pinball loss, coverage, bias). Read-only; no promotion.

**Built (M4):** `edgeloop research generation-run <paper_run> <generation_id> <as_of> <start_index>
<window_sessions> <lineage_key> [--seed N] [--max-candidates N]` — reviews the paper run as of `as_of`
(Critic), proposes bounded candidates (Researcher), and registers and backtests each as a trial (no
verdict yet, read-only toward risk/execution/promotion). `edgeloop research generation-evaluate
<generation_id> [--gates path]` — Holm-adjusts and judges every trial registered in that generation.
`approved_by` is never set by either command; both are synthetic-only by default (`--gates` defaults to
`configs/experiments/evaluation_gates.synthetic.yaml`).

**To be built:** `edgeloop start | status | stop`, plus `data import|validate`, `run backtest`, `scout`, `experiment register|evaluate|show`, `journal show`, `export`. `start` takes a lock file (single instance), picks the configured port or fails with the owning PID, waits for `/health`, opens the browser. No launch-at-login.

## 8. Non-functional targets (to be measured, not yet verified)
100 instruments × 5 years: baseline run under 10 min on Apple Silicon; warm paginated views under 1 s; full synthetic demo under 5 min; offline by default; no telemetry.

## 9. Optional Claude provider (M4, late)
`ResearchAssistant` interface with `OfflineProvider` (default) and `ClaudeProvider`. Input: an allow-listed schema of aggregates whose lineage permits third-party processing. Output: schema-validated hypothesis JSON; anything else is discarded. No tools, filesystem or SQL are given to the model. Per-request and monthly token and cost caps; fail closed when exhausted. API billing is separate from a Claude subscription; verify current pricing and model IDs at integration time.
