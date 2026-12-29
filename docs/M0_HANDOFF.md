# M0 Handoff (2026-12-23)

> Historical M0 record. Current state: [M1_REPORT](M1_REPORT.md) and [DECISIONS](DECISIONS.md).

Specifications are drafted for review. No code, installs, accounts or data downloads.

## 1. Problem and solution
Bots repeat one strategy and cannot prove a replacement is better. EdgeLoop separates a frozen trading loop from a learning loop that must pass pre-registered tests, a forward shadow run and human approval. Details: [PRD](PRD.md).

## 2. Documentation map
All **Draft, awaiting review**: PRD, TRD, ARCHITECTURE, DATABASE_SCHEMA, ALGORITHMS, APP_FLOW, DESIGN_SYSTEM, FRONTEND_ARCHITECTURE, RISK_POLICY, VALIDATION_PROTOCOL, EXPERIMENT_DESIGN, IMPLEMENTATION_PLAN, TEST_PLAN, DATA_SOURCES, DATA_RIGHTS, THREAT_MODEL, DECISIONS, RUNBOOK (in `docs/`); README, CLAUDE, AGENTS, CHANGELOG, TASKS, BUGS, SECURITY, CONTRIBUTING, `.env.example`, `.gitignore` (root). **Not created:** LICENSE (D-11), source folders, CI (M1-01). **Incomplete:** evaluation gate values (D-08).

## 3. Diagrams
Component, learning cycle, data flow, deployment, sequences: [ARCHITECTURE](ARCHITECTURE.md).

## 4. Schema and invariants
[DATABASE_SCHEMA](DATABASE_SCHEMA.md): DDL, ER diagram. Key: ledger-derived holdings; no order without a permitting risk decision; one champion; human hash-bound approval; append-only audit.

## 5. Milestones
M1 data and baseline → M2 accounting and risk (UI shell starts) → M3 ML → M4 learning → M5 controlled adoption → M6 product. About 16–23 person-weeks, low confidence. [Plan](IMPLEMENTATION_PLAN.md), [tasks](../TASKS.md).

## 6. Risks, bugs, acceptance
Anticipated: [PRD §9](PRD.md). Observed (EdgeCore): [BUGS](../BUGS.md). Acceptance: [TEST_PLAN](TEST_PLAN.md).

## 7. Founder decisions
[DECISIONS](DECISIONS.md) D-01…D-12.

## 8. Free-data plan
[DATA_SOURCES](DATA_SOURCES.md), [DATA_RIGHTS](DATA_RIGHTS.md). Synthetic offline fallback; Upstox private use after approval; NSE MCP unsuitable for simulation or learning.

## 9. Graphical terminal
[APP_FLOW](APP_FLOW.md), [DESIGN_SYSTEM](DESIGN_SYSTEM.md), [FRONTEND_ARCHITECTURE](FRONTEND_ARCHITECTURE.md), API and CLI in [TRD](TRD.md).

## Not verified
SEBI circular text and NSE implementation standard (pages returned no readable text; secondary sources say the retail algo framework applies to brokers from 1 April 2026; with no orders, v1 is our inference outside it); Bailey et al. full text; NSE MCP endpoints and tool schemas; Upstox adjustment, delisting and calendar behaviour; library licences and versions; official fee rates. Qualified review is required before any live, commercial or public-signal use.
