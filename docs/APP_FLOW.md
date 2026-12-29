# App Flow

> **M2 status:** four views exist on one page (tabs, no URL routes): Command Centre, Market Scout,
> Portfolio & Risk, Trade Journal. Everything else below is the M0 target design.

## Built flow
```mermaid
flowchart LR
  O[Open printed address] --> C[Command Centre: open a run, advance sessions]
  C --> S[Market Scout: setups and rejections by date]
  C --> P[Portfolio & Risk: limits, pending orders, pause/halt/reset/resume, confirm exits]
  C --> J[Trade Journal: search, trace decision to fills, fees, outcome]
```

## Route map
| Route | Screen |
|---|---|
| `/onboarding` | Synthetic demo, import, permissions, simulation settings |
| `/` | Command Centre |
| `/scout` | Market Scout |
| `/portfolio` | Portfolio & Risk |
| `/journal`, `/journal/:decisionId` | Trade Journal and timeline |
| `/critic` | Critic Lab |
| `/strategies`, `/strategies/:versionId` | Strategy Lab, lineage, diff |
| `/experiments/:id` | Validation Centre |
| `/arena/:experimentId` | Strategy Arena |
| `/approvals`, `/approvals/:id` | Approval Centre |
| `/agents` | Agent Activity |
| `/settings` | Data, simulation, budgets, risk, storage, export |

## Primary flow
```mermaid
flowchart LR
  A[Launch] --> B{Data?}
  B -- demo --> C[Synthetic]
  B -- import --> D[Manifest + rights] --> E[Validate]
  C --> E --> F[Run baseline] --> G[Inspect paper trade] --> H[Review] --> I[Propose] --> J[Register test] --> K[Arena]
  K -- not passed --> L[Recorded, champion kept]
  K -- passed --> M[Shadow] --> N[Human approval] --> O[Activate next version]
```

## Blocked transitions
Every disabled action shows the exact reason code and next step, for example "Cannot register: 8 gate values unset", "Cannot approve: report changed since you opened this page (reload)", "Cannot run: latest session 2026-12-22 missing".

## Screens
| Screen | Shows | Primary actions |
|---|---|---|
| Command Centre | Champion, last scan, equity curve, cash and exposure, data health, state, pending approvals | Run scout, pause |
| Market Scout | Universe, scores, uncertainty, filters, blocked reasons | Open decision |
| Portfolio & Risk | Positions, limit usage, stresses, drawdown | Pause, halt, reset |
| Journal | Search; signal → risk → order → fill → review; trades not taken | Open evidence |
| Critic Lab | Recurring categories, examples, frequency, uncertainty | Draft hypothesis |
| Strategy Lab | Hypotheses, bounded config editor, lineage, diff | Register |
| Arena | Version timeline, cumulative net return, drawdown, turnover, regimes, uncertainty, costs, gates; points link to run and decision | Inspect |
| Validation Centre | Side by side, folds, all trials, gate pass/fail | Start shadow |
| Approval Centre | Immutable packet and hashes; history | Approve / reject |
| Agent Activity | Six cards: state, last job, evidence, structured output, next action | Open job |
| Settings | Imports, assumptions, budgets, policy, storage, export | |

## Onboarding
1. Choose demo or import. 2. Review storage location and permissions (external integrations off). 3. Simulation settings (starting cash, costs, sample risk policy, clearly labelled). 4. Run with visible progress. 5. Open one decision trace.

## States every data view handles
Loading (skeleton), empty (what to do next), successful-no-change, error (code, correlation ID, retry), stale (banner with age), backend disconnected (last values dimmed and timestamped), job cancelled or failed (no partial charts).
