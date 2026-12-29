# Reproducible synthetic demo

A short, scripted walk-through using nothing but synthetic data and the commands already in
`README.md`. It demonstrates install → run → inspect → back up → restore, deterministically. It
is **not** RP-5's fuller, narrated demo (Critic groups a loss cluster, named rejection controls,
an attempted approval against a real, honestly-refused `promotion.approve()` call) -- that stays
its own future milestone in `docs/V0_1_RESEARCH_PREVIEW_ROADMAP.md` and is explicitly scoped to
never fabricate a `PASSED` trial. This script only covers what RP-3 needed verified: that a fresh
install reliably reproduces the same result, and that backup/restore actually round-trips it.

## Run it

Use an isolated data directory so this never touches your real one:

```bash
uv run edgeloop --data-dir /tmp/edgeloop-demo paper demo --sessions 120 --seed 7
```

Expected output (the run id is random; the NAV, cash, drawdown and session count are not --
rerunning this with the same `--seed` on a clean data directory reproduces them exactly):

```
PAPER · SYNTHETIC · simulated feed, not forward evidence
run <random 32-hex id>  risk RUNNING  policy synthetic-test-v1
sessions 120/248  data to 2026-03-25  NAV ₹1,072,834.32  cash ₹367,364.53  drawdown 0.36%
Browse:  edgeloop start
Check:   edgeloop paper reconcile <run>
```

Inspect it:

```bash
uv run edgeloop --data-dir /tmp/edgeloop-demo paper show <run>
uv run edgeloop --data-dir /tmp/edgeloop-demo audit        # N audit events, chain intact
uv run edgeloop --data-dir /tmp/edgeloop-demo start        # browse it at 127.0.0.1
```

## Back up and restore it

```bash
uv run edgeloop --data-dir /tmp/edgeloop-demo backup /tmp/edgeloop-demo-backups
uv run edgeloop --data-dir /tmp/edgeloop-demo-restored restore \
  /tmp/edgeloop-demo-backups/edgeloop-backup-<timestamp>
uv run edgeloop --data-dir /tmp/edgeloop-demo-restored paper show <run>
```

The restored run shows the identical run id, NAV, cash and drawdown, and the audit-chain
verification that `restore` runs automatically reports the same event count, intact.

## What this demo does not show

- A genuine `PASSED` research trial -- none has ever occurred (every real trial through the
  learning loop has reached `INCONCLUSIVE` or `REJECTED`; see `docs/ENGINE_READINESS_MATRIX.md`).
  This demo does not attempt to construct one.
- The Approval Centre's eligibility check against a real shadow run, or the honest-refusal path
  through `promotion.approve()` -- RP-5's scope, not reproduced here.
- Anything involving real market data, a broker, or live execution -- permanently out of scope.
