# Runbook

> **RP-3 status (2026-12-29):** `edgeloop status`, `stop`, `backup` and `restore` now exist (see
> the README's command table). `stop` sends SIGTERM and waits for a real exit, up to `--timeout`
> seconds; it never escalates to SIGKILL, so a stuck process leaves the lock in place and an error
> instead of a false "stopped". Ctrl-C still works in the foreground terminal either way.

| Situation | Procedure |
|---|---|
| Start / stop | `edgeloop start`, `edgeloop status`, `edgeloop stop` |
| Port busy | status shows owner PID; stop it or change port |
| Stale data | decisions block; import or sync; never edit timestamps |
| RISK_REVIEW / HALTED | inspect incident, reconcile, record reason, human reset |
| Job stuck | check heartbeat; cancel; restart recovers leases |
| Provider error or token expiry | provider marked unavailable; renew token yourself; start a new run |
| Bad promotion | roll back in Approval Centre; applies at next weekly boundary |
| Backup / restore | stop, back up DB and manifests, restore, verify ledger replay and hash chain |
| Suspected token leak | revoke in the Upstox console first, then investigate |

## Paper trading (M2)
| Situation | Action |
|---|---|
| State is RISK_REVIEW or HALTED | Read `edgeloop paper risk`; confirm exits if wanted; `reset` (if halted), then `resume`, each with a reason |
| Advance failed or was interrupted | Run it again; completed sessions are kept, the interrupted one left nothing |
| `CODE_CHANGED` | The code differs from the run's; create a new run |
| Suspect numbers | `edgeloop paper reconcile <run>` and `edgeloop audit` |
| UI says no valid session | Restart `edgeloop start` and use the address it prints |
