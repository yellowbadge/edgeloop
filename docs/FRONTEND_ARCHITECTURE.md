# Frontend Architecture

> **M2 status (as built):** `App.tsx` (tabs, badge, reload after every change), `views/` (four), `api.ts`
> (hand-written types matching the Pydantic response models; drift is not yet checked in CI),
> `common.tsx`. No router, query library, charts or SSE. Auth is a session token from the URL fragment,
> kept in `sessionStorage` and sent as a header; there is no cookie. The design below is the later target.

`frontend/src/{app,components,features,api,hooks,styles}`.

```
AppShell
├─ Sidebar
├─ StatusStrip (mode, source kind, strategy, freshness, state, backend health)
├─ Workspace
│  └─ features/{onboarding,command,scout,portfolio,journal,critic,strategy,arena,validation,approval,agents,settings}
└─ DetailPanel (DecisionInspector, JobInspector)
Shared: DataTable, TimeSeriesChart, MetricStat, GateList, HashTag, ReasonBadge, AsyncBoundary, ConfirmDialog
```

- Server state: TanStack Query. UI state: local/URL. No business rules, risk maths or verdicts computed in the browser.
- API client and types generated from OpenAPI; contract drift fails CI.
- Jobs: SSE `/events` invalidates queries; polling fallback; updates are incremental. Closing the tab never affects jobs.
- Arena links: each chart point carries `run_id` and `decision_id`.
- Errors: typed `code` maps to message and next step; 409 forces refetch and a fresh confirmation.
- Security: no secrets or provider credentials in JS; strict CSP, no third-party scripts, fonts or analytics; session cookie plus CSRF header.
- Testing: Vitest + Testing Library; axe; Playwright flows on synthetic data with screenshots at 1440, 1024 and 390 px.

## Usability acceptance (M6)
Unaided first-time user: completes demo in ≤ 15 min; identifies PAPER and SYNTHETIC within 5 s; explains one HOLD and one BLOCKED; states why a candidate was rejected; approves the eligible candidate and finds its audit entry; uses no terminal after launch.

## Backlog
Tasks `UI-01…UI-10` in [TASKS.md](../TASKS.md).
