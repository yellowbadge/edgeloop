# End-to-end demo: Scout → paper trading → Critic → Researcher → Validator → refused promotion

RP-5's fuller, narrated demo: a real run through the whole research loop on synthetic data,
ending in a genuinely rejected challenger and a genuinely refused promotion attempt. Nothing
here is scripted toward that outcome -- the only choices made are the dataset size/seed and the
evaluation window length, which are ordinary experiment-design parameters; the gates, thresholds
and validator are untouched. This is **not** a guarantee that every seed produces a `REJECTED`
verdict -- it reproduces the specific run documented below.

This supersedes `docs/SYNTHETIC_DEMO.md`'s "not yet shown" list: this script shows Critic
findings, Researcher-proposed candidates, a real Validator verdict, and the refusal path through
`shadow start`, all without fabricating a `PASSED` trial.

## 1. Ingest a year-scale synthetic dataset

The CLI's `paper demo` convenience command uses a fixed, smaller dataset. To get a full calendar
year of matured evaluation history, ingest directly:

```bash
mkdir -p /tmp/edgeloop-e2e-demo
uv run python -c "
from pathlib import Path
from trader.orchestration.services import Services
from trader.data.providers import SyntheticProvider
services = Services(Path('/tmp/edgeloop-e2e-demo'))
snap, issues = services.ingest(SyntheticProvider(seed=11, n_sessions=900))
print('snapshot', snap)
"
```

Expected output (deterministic for `seed=11, n_sessions=900`):

```
snapshot c83271a13b2e9eab3736eb4cfba2a246956507dd1eb6ca50973c47688f8ced8f
```

## 2. Create and advance a paper run

```bash
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo paper create c83271a13b2e9eab3736eb4cfba2a246956507dd1eb6ca50973c47688f8ced8f
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo paper advance <run> --sessions 300
```

Expected (the paper-run id is seed-derived and reproduces exactly for this snapshot; NAV, cash
and drawdown reproduce exactly too):

```
processed 300 of 300 sessions
PAPER · SYNTHETIC · simulated feed, not forward evidence
run 07d9d82c36c8e9275540675c5bc3b6e9  risk RUNNING  policy synthetic-test-v1
sessions 300/648  data to 2026-12-10  NAV ₹1,075,307.35  cash ₹746,388.97  drawdown 2.33%
```

This is the real Scout + risk-gated paper-trading loop: every decision in this run's Trade
Journal came from the same momentum-trend baseline, filtered through the same independent risk
gate used throughout EdgeLoop, deciding only on data with `available_at <= cutoff`.

## 3. Run Critic + Researcher on a full-year evaluation window

```bash
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo research generation-run <run> gen-demo-fullyear 2026-12-10 560 248 demo-fullyear --seed 2
```

Expected (trial ids are freshly generated each run, so yours will differ from these; the two
candidates themselves -- fields, old/new values and finding count -- reproduce exactly):

```
findings: 5
registered <trial-a>  target_weight -> 0.08
registered <trial-b>  max_vol -> 0.65
```

This single command is the real pipeline, not a fixture: Critic (`critic.review` / `persist`)
finds patterns in the paper run's own decision history, then Researcher (`researcher.propose`)
turns them into concrete parameter-change candidates, each registered and backtested as a trial.

## 4. Run the Validator

```bash
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo research generation-evaluate <run> gen-demo-fullyear
```

Expected (same two trial ids as step 3; the verdicts, confidence and failed gates reproduce
exactly):

```
<trial-a>  REJECTED      confidence=0.9500  ['min_stressed_excess_return_pct']
<trial-b>  INCONCLUSIVE  confidence=0.9500  ['materiality_margin_pct', 'min_point_estimate_pct']
```

The `target_weight -> 0.08` candidate (`<trial-a>`) is genuinely **rejected**: under stress, its
excess return over the baseline falls short of the required minimum (observed −0.51% against a
≥0.00% threshold). The `max_vol -> 0.65` candidate (`<trial-b>`) is genuinely **inconclusive** --
not enough margin or point-estimate evidence to decide either way yet. Neither verdict was
arranged; they are what the Holm-adjusted Validator produced from this run's real backtest
results.

The CLI only prints an 8-character trial-id prefix. To get the full id `shadow start` needs
(below), either copy it from this output or look it up:

```bash
uv run python -c "
from pathlib import Path
from trader.orchestration.services import Services
from trader.orchestration.learning_loop import list_experiments
services = Services(Path('/tmp/edgeloop-e2e-demo'))
with services.engine.connect() as c:
    for e in list_experiments(c, 'gen-demo-fullyear'):
        print(e['trial_id'], e['status'], e['hypothesis']['field'])
"
```

## 5. Try to promote the rejected candidate, and watch it get refused

```bash
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo shadow start <trial-a full id>
```

Expected:

```
CONFLICT: trial <trial-a full id> has no PASSED verdict
```

(exit code 2). `shadow start` re-verifies the trial's verdict at the moment it is called, not at
whatever a cached status says -- there is no way to shadow, let alone promote, a trial that is not
currently `PASSED`. This is the actual refusal path, the same one a real operator would hit.

```bash
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo promotion current   # no promotion has ever been approved
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo promotion history   # (empty: append-only log, nothing recorded)
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo audit                # N audit events, chain intact
```

## 6. Browse it

```bash
uv run edgeloop --data-dir /tmp/edgeloop-e2e-demo start
```

Select the 300-session paper run in Command Centre's run selector. Research Lab shows the same 5
Critic findings and both trial verdicts, with the REJECTED trial's full gate table showing
`min_stressed_excess_return_pct` as the breached gate. Approval Centre shows no active champion
and an empty promotion history. Screenshots of this exact state are in
`docs/screenshots/rp2-rp5-release/`.

## What this demo does not show

- A `PASSED` trial, or a successful promotion -- out of scope by explicit instruction; no
  calibration search was run to try to produce one.
- Real market data, a broker connection, or live execution -- permanently out of scope.
