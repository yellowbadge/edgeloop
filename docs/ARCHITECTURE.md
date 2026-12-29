# Architecture

> **M4 status:** the trading loop and the M3 learning/registry pipeline below are implemented and
> import direction is enforced by `tests/security/test_boundaries.py`. **M4 adds the
> self-improving research and validation loop**: `trader.critic` (deterministic trade review ->
> structured findings), `trader.researcher` (bounded hypothesis generator over an allowlist of
> `StrategyConfig` fields, never arbitrary code), `trader.experiments` (the holdout/experiment
> registry, moved up from the original M5 plan), and a two-phase `trader.orchestration.
> learning_loop` (`run_generation` then `evaluate_generation`, so Holm's multiple-testing
> correction sees the whole registered family before any trial is judged) calling
> `trader.validation.gates` (the pre-existing D-08 logic, reused unmodified) against a
> synthetic-only test fixture. None of this can place an order, change a risk policy, or activate a
> strategy (four dedicated boundary tests). A synthetic PASS is recorded as a verdict, never an
> action; `approved_by` is never set by this code. The optional Claude API, the shadow-run step and
> the approval/promotion workflow below (`SH`, `H`, `VR`, `PAPER_ACTIVE`) are still M5 target
> design, not built.

## As built (M2 + M3 + M4)
```mermaid
flowchart LR
  UI[React, 5 views] -- "token header" --> API[FastAPI 127.0.0.1]
  CLI[edgeloop] --> PS
  API --> PS[PaperService]
  PS --> EN[paper.engine: one session]
  EN --> SC[features + scout] --> SG[signals] --> RG{risk.gate} --> SIM[execution.simulator] --> LG[portfolio.ledger]
  EN --> ST[(SQLite event logs)]
  API --> SV[Services: datasets, research replay]
  CLI --> SV
  CLI --> RS[research.run_diagnostics]
  API --> RV[GET research.list_model_versions]
  RS --> LRN[learning: labels, splits, models, calibration]
  LRN --> REG[(registry: model_versions, append-only)]
  RV --> REG
  CLI --> RGR["research generation-run / generation-evaluate"]
  RGR --> CR2[critic.review] --> RS2[researcher.propose] --> EXP[(experiments: trials, holdout)]
  EXP --> BT[orchestration.backtest: real risk-gated PaperService, both arms]
  BT --> VAL2["validation.gates.evaluate (Holm-adjusted)"]
  VAL2 --> EXP
  API --> RV2["GET research.{findings,generations,experiments}"]
  RV2 --> EXP
```
One session: corporate actions, fills of earlier orders (re-checked by the gate), valuation, loss limits,
new risk-checked orders, outcome labels. All of it commits in one transaction or none of it does.

The `learning`/`registry` pipeline shares `features` and the dataset with the trading loop but
writes nothing into it: it cannot touch `signals`, `risk.gate`, `execution` or `paper` (enforced by
`tests/security/test_boundaries.py`). `research.run_diagnostics` is a CLI action, not a GET route,
so it stays consistent with the API's rule that only a GET is side-effect-free; the API route only
reads what has already been registered. The M4 loop (`critic` -> `researcher` -> `experiments` ->
`backtest` -> `validation.gates`) is the same shape, reusing the same rule: `generation-run` and
`generation-evaluate` are CLI actions (they write trials and verdicts); the three
`GET /api/v1/research/*` routes only read what those actions already registered. `critic` and
`researcher` cannot import `risk`, `execution`, `paper` or `orchestration` at all (two further
dedicated boundary tests); `experiments` cannot import those plus `signals`/`scout`/`critic`/
`researcher`.

Contracts live in [TRD.md](TRD.md); tables in [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md).

## Principles
1. Two loops share data and journal, never write paths. The learning loop cannot change what is running; only an approval event can.
2. Domain services are the only writers. API and CLI are thin adapters.
3. The risk gate is a mandatory function of the order path, not an advisor.
4. State machines plus an append-only event log. No agent framework.
5. "Agent" means a named service with narrow inputs and outputs. All six work with no LLM.

## Component boundaries

> Critic and Researcher below are now `trader.critic`/`trader.researcher`, built in M4 (see "As
> built" above). The candidate/approval registry (`REG` here) remains M5 target design: M4 built
> `trader.experiments` for holdout/experiment tracking, not an activation or approval table. The
> Validator (`VAL` below) is `trader.validation.gates.evaluate`, called from
> `trader.orchestration.learning_loop`, not a separate subprocess -- that part of the diagram is
> still aspirational; M4's Validator runs in-process, synchronously, inside `generation-evaluate`.
> The shadow run (`SH`), human review (`H`) and `PAPER_ACTIVE` activation remain M5 target design.

```mermaid
flowchart TB
  subgraph Client
    UI[React UI]; CLI[Typer CLI]
  end
  subgraph Backend["Local FastAPI + services (127.0.0.1)"]
    API[API and session guard]
    ORCH[Orchestration and job supervisor]
    DATA[data + rights gate]
    SCOUT[features / scout]
    TRADER[signals]
    RISK[risk gate]
    EXEC[execution + portfolio]
    JOURNAL[journal]
    CRITIC[critic]
    RES[researcher]
    REG[registry + approvals]
  end
  VAL[[Validator process]]
  DB[(SQLite)]; PQ[(Parquet / DuckDB)]
  LLM[/Optional Claude API, off by default/]
  UI --> API; CLI --> ORCH; API --> ORCH
  ORCH --> DATA --> SCOUT --> TRADER --> RISK --> EXEC --> JOURNAL
  JOURNAL --> CRITIC --> RES --> REG
  ORCH --> VAL
  VAL -- verdict --> REG
  DATA --> PQ
  EXEC --> DB; JOURNAL --> DB; REG --> DB
  VAL -. read-only .-> PQ
  RES -. permitted summaries only .-> LLM
```
The CLI calls the same application services in-process when the backend is stopped, and through the API when it runs, so there is one writer.

## Trading loop and learning cycle
```mermaid
flowchart LR
  subgraph T[Trading loop]
    M[Market data] --> U[Point-in-time universe] --> F[Features] --> S[Scout] --> G[Signal engine] --> K{Risk gate} --> P[Paper execution] --> L[Ledger] --> J[(Journal)]
  end
  subgraph N[Learning loop]
    J --> C[Critic] --> R[Researcher] --> CR[Candidate registry] --> V{Validator}
    V -- REJECTED / INCONCLUSIVE --> ARCH[Recorded, champion kept]
    V -- PASSED --> SH[Shadow run] --> H{Human review}
    H -- approve --> VR[Version registry]
    H -- reject --> ARCH
  end
  VR -- next cycle boundary --> G
```

## Data flow
```mermaid
flowchart LR
  P[Provider adapter] --> RG{Rights: ingest and persist?} -- no --> X[Blocked + audit]
  RG -- yes --> VQ[Validate] --> SN[Immutable snapshot + manifest]
  SN --> FE[Features, known by cutoff only] --> DEC[Decisions] --> LED[Ledger]
  SN -. lineage and rights .-> FE -.-> DEC -.-> OUT[Exports / third-party calls]
  OUT --> RG2{Rights: export?}
```

## Deployment
```mermaid
flowchart TB
  subgraph Mac["One Mac, one user"]
    B[Browser] -- "http://127.0.0.1:PORT" --> S[uvicorn: API + static UI]
    S --> W[Worker subprocesses]
    S --> V[Validator subprocess]
    S --> D[("~/Library/Application Support/EdgeLoop")]
    L[edgeloop launcher] --> S
    KC[OS Keychain] -. read-only token, later .-> S
  end
  S -. "off unless enabled" .-> EXT[Upstox GET endpoints]
```

## Sequence: weekly paper cycle
```mermaid
sequenceDiagram
  participant O as Orchestrator
  participant D as Data
  participant T as Scout/Trader
  participant R as Risk
  participant E as Paper exec
  participant J as Journal
  O->>D: snapshot as of cutoff
  D-->>O: snapshot id or BLOCKED(stale)
  O->>T: decide(snapshot, portfolio, strategy_version)
  T-->>J: signals incl. rejected
  T->>R: proposed targets
  R-->>J: permit or reason codes
  R->>E: permitted orders, sells first
  Note over E: next session
  O->>E: settle(opens)
  E->>J: fills, partials, unfilled
  E->>R: reconcile against limits
```

## Sequence: challenger to approval
```mermaid
sequenceDiagram
  participant H as Human
  participant Re as Researcher
  participant Rg as Registry
  participant V as Validator
  Re->>Rg: hypothesis + bounded config
  H->>Rg: register (freezes protocol, data hashes, budget)
  Rg->>V: evaluate(champion, challenger, protocol_hash)
  V-->>Rg: verdict + report hash (no test metrics to Researcher)
  Rg->>Rg: PASSED → SHADOW_RUNNING
  Rg-->>H: review packet after minimum duration
  H->>Rg: approve(candidate, report, risk hashes, typed confirmation)
  Rg->>Rg: verify hashes unchanged → PAPER_ACTIVE at next boundary
```

## Experiment state machine
```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> REGISTERED
  REGISTERED --> BACKTESTED
  BACKTESTED --> VALIDATION_PASSED
  BACKTESTED --> REJECTED
  BACKTESTED --> INCONCLUSIVE
  VALIDATION_PASSED --> SHADOW_RUNNING
  SHADOW_RUNNING --> REVIEW_REQUIRED
  SHADOW_RUNNING --> REJECTED
  REVIEW_REQUIRED --> APPROVED
  REVIEW_REQUIRED --> REJECTED
  APPROVED --> PAPER_ACTIVE
  PAPER_ACTIVE --> RETIRED
  PAPER_ACTIVE --> ROLLED_BACK
```

## Reuse from EdgeCore
EdgeCore (`~/Documents/Projects/EdgeCore`, left untouched) is a smaller predecessor with a related thesis. Recommendation: **new repository; port modules one at a time, each with tests, fixing defects on the way**. Do not copy wholesale.

| EdgeCore module | Verdict | Reason |
|---|---|---|
| `simulate/ledger.py` | Port and extend | Sound append-only projection; add corporate actions |
| `reports/splits.py`, `bootstrap.py` | Port and fix | Require a seed (BUG-001) |
| `data/time_contract.py`, `contracts.py` | Port ideas | Good `known_at` discipline; add rights and lineage |
| Property tests (point-in-time, ledger) | Port | Good invariant starting point |
| `paper/session.py`, `run_loop.py` | Redesign | State machine useful; merge with one execution engine |
| `simulate/engine.py` | Rewrite | BUG-003, BUG-004; no risk gate |
| `simulate/costs.py` | Rewrite | BUG-002 |
| `policy/hurdle.py` | Port as a candidate | Matches the adaptive-threshold experiment |
| `api/`, `cli/`, `0001_init.sql` | Reference only | Schema lacks rights, registry, approvals |
