# Database Schema

> **M1 status:** nine of these tables exist, in `src/trader/db/migrations/versions/0001_m1.py`, which is authoritative where it differs from the DDL below. The rest arrive with their milestones.
> **M3 status:** `model_versions` (`0003_registry.py`) exists too -- see §0b.
> **M4 status:** `critic_findings`, `experiment_events`, `holdout_windows` (`0004_learning_loop.py`) exist too -- see §0c.

Status: Draft. SQLite, WAL, `foreign_keys=ON`. IDs are ULID text; `*_hash` is SHA-256 hex; times are UTC ISO-8601 text; money is integer paise; JSON is text checked with `json_valid`. Large observations (`market_bars`, `universe_membership`, `corporate_actions`, features) live in Parquet, described in §3.

## 0. Built in M2 (`0002_paper.py`, authoritative)
All tables below are append-only by trigger. `write_lock` is the one mutable row; updating it serialises
paper writers. Order status and risk state are the latest event, never an updated column.
```mermaid
erDiagram
  dataset_snapshots ||--o{ paper_runs : feeds
  paper_runs ||--o{ paper_steps : processed
  paper_runs ||--o{ paper_ledger : books
  paper_runs ||--o{ decisions : journals
  decisions ||--o| decision_outcomes : matures
  decisions ||--o| paper_orders : proposes
  paper_orders ||--o{ order_events : lifecycle
  paper_runs ||--o{ paper_valuations : values
  paper_runs ||--o{ config_events : reconfigured
  paper_runs ||--o{ job_events : progress
  risk_events }o--o| paper_runs : "account-wide"
```

## 0b. Built in M3 (`0003_registry.py`, authoritative)
`model_versions` is append-only by the same trigger pattern. One row per fitted model (`no_skill`,
`rule_based`, `ridge`, `lightgbm_quantile`); nothing here is a promotion or a running strategy.

| Column | Type | Notes |
|---|---|---|
| `id` | text pk | |
| `kind` | text | `CHECK IN ('no_skill','rule_based','ridge','lightgbm_quantile')` |
| `dataset_snapshot_id` | text | `REFERENCES dataset_snapshots(id)` |
| `feature_manifest_hash` | text | sha256 of the ordered feature-column tuple (`learning.models.FEATURE_MANIFEST`) |
| `split_hash` | text | sha256 of the train/tune/test decision counts |
| `config_json` / `config_hash` | text | training configuration (seed, hyperparameters) |
| `source_revision` | text | `orchestration.services.code_hash()` |
| `artifact_format` | text | `CHECK IN ('none','json','lightgbm_text')` -- never a pickle format |
| `artifact_text` | text | the model's parameters, in that format; `''` for `no_skill`/`rule_based` |
| `artifact_hash` / `metrics_json` / `metrics_hash` | text | checked again before `load()` deserializes `artifact_text` |
| `created_at` | text | |

## 0c. Built in M4 (`0004_learning_loop.py`, authoritative)
All three tables are append-only by the same trigger pattern.
```mermaid
erDiagram
  paper_runs ||--o{ critic_findings : reviews
  critic_findings }o--o{ decisions : links
  experiment_events }o--|| experiment_events : "registered -> running -> terminal (one trial)"
  experiment_events ||--o| holdout_windows : "terminal verdict writes"
```

**`critic_findings`** -- true append-only: `id` is a content hash of `(category, decision_ids, observation)`,
so re-running the Critic over the same data is naturally idempotent (a second `persist()` call inserts
nothing new, checked by `tests/unit/test_critic.py`).

| Column | Type | Notes |
|---|---|---|
| `id` | text pk | sha256 of `canonical({category, decision_ids, observation})`, truncated |
| `paper_run_id` | text | `REFERENCES paper_runs(id)` |
| `as_of` | text | the review cutoff date; no decision after this date was read |
| `category` | text | `forecast_error`, `entry_exit_quality`, `drawdown_concentration`, `regime_sensitivity`, `missed_opportunity`, `unjustified_no_trade` |
| `decision_ids_json` | text | the decisions the finding is traceable to; `[]` for a pure statistic with no single linked decision |
| `sample_count` | integer | |
| `observation` | text | what was measured -- never phrased as a causal claim |
| `pattern` | text, nullable | a hypothesis-shaped reading of the observation, or `NULL` if none is drawn |
| `uncertainty` | text | an explicit caveat (sample size, single-path risk, aggregation limits) |
| `created_at` | text | |

**`experiment_events`** -- an event log, one row per trial lifecycle event; a trial's current state is the
fold of its own event history (`experiments.status()`), never an edited row. Mirrors `job_events`/
`order_events`'s pattern.

| Column | Type | Notes |
|---|---|---|
| `seq` | integer pk | autoincrement, orders every event globally |
| `trial_id` | text | a UUID, stable across all of one trial's events |
| `generation_id` | text | several trials share one generation; Holm's correction is computed over the whole family |
| `event` | text | `registered`, `running`, `passed`, `rejected`, `inconclusive`, `abandoned`, `reviewed` |
| `hypothesis_json` / `finding_ids_json` | text | set at `registered`; which Critic findings motivated this trial |
| `dataset_snapshot_id`, `champion_config_hash`, `challenger_config_hash`, `policy_hash`, `source_revision` | text | set at `registered`; every hash the verdict is bound to |
| `window_start` / `window_end` / `lineage_key` / `window_fingerprint` | text | set at `registered`, computed from the dataset calendar before any backtest runs |
| `metrics_json` | text | set at `running` (raw paired arm data) and again at the terminal event (the computed `Metrics`, NaN already converted to `null`) |
| `failed_gates_json` | text, nullable | set at the terminal event |
| `reviewed_by` / `review_note` | text, nullable | set only at `reviewed`; `reviewed_by` must start with `human:` or `experiments.record_review` refuses it |
| `at` | text | |

**`holdout_windows`** -- one row per `(lineage_key, window_fingerprint)` a terminal verdict has actually
consumed, written only from `experiments.record_verdict()`. `generation_id` lets `window_reused()` exclude
the generation currently being judged, so several trials sharing one window *within* a generation (what
Holm's correction is for) is never confused with a *later* generation re-scoring an already-judged window.

| Column | Type | Notes |
|---|---|---|
| `seq` | integer pk | autoincrement |
| `lineage_key` | text | identifies a strategy lineage, not just one dataset/window pair |
| `window_fingerprint` | text | sha256 of `(dataset_snapshot_id, window_start, window_end)` |
| `trial_id` | text | which trial's verdict consumed it |
| `generation_id` | text | the generation that first consumed this window |
| `outcome` | text | the verdict that consumed it (`passed`/`rejected`/`inconclusive`/`abandoned`) |
| `at` | text | |

## 1. ER overview (M0 target design)
```mermaid
erDiagram
  data_providers ||--o{ data_rights_policies : has
  data_providers ||--o{ ingestion_runs : performs
  data_rights_policies ||--o{ dataset_snapshots : governs
  ingestion_runs ||--o| dataset_snapshots : produces
  strategies ||--o{ strategy_versions : has
  strategy_versions ||--o{ runs : executes
  dataset_snapshots ||--o{ runs : feeds
  runs ||--o{ signals : emits
  signals ||--o{ risk_decisions : checked_by
  risk_decisions ||--o| orders : permits
  orders ||--o{ fills : receives
  runs ||--o{ ledger_entries : books
  signals ||--o{ trade_reviews : reviewed_in
  hypotheses ||--o{ experiments : tested_by
  experiments ||--o{ experiment_trials : includes
  experiments ||--o{ forward_runs : shadows
  experiments ||--o{ approvals : decided_by
  approvals ||--o{ deployment_events : enables
```

## 2. Tables
```sql
CREATE TABLE instruments (
  id TEXT PRIMARY KEY, exchange TEXT NOT NULL, symbol TEXT NOT NULL, isin TEXT,
  sector TEXT, active_from TEXT NOT NULL, active_to TEXT,
  UNIQUE (exchange, symbol, active_from));
CREATE INDEX ix_instruments_isin ON instruments(isin);

CREATE TABLE data_providers (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)));

CREATE TABLE data_rights_policies (
  id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES data_providers(id),
  terms_url TEXT, checked_at TEXT NOT NULL, permissions_json TEXT NOT NULL CHECK (json_valid(permissions_json)),
  review_status TEXT NOT NULL CHECK (review_status IN ('unreviewed','reviewed','revoked')),
  version_hash TEXT NOT NULL UNIQUE);

CREATE TABLE ingestion_runs (
  id TEXT PRIMARY KEY, provider_id TEXT NOT NULL REFERENCES data_providers(id),
  request_scope_json TEXT NOT NULL, received_at TEXT, validation_report_json TEXT,
  status TEXT NOT NULL CHECK (status IN ('pending','succeeded','failed','blocked')), error_code TEXT);

CREATE TABLE dataset_snapshots (
  id TEXT PRIMARY KEY, ingestion_run_id TEXT UNIQUE REFERENCES ingestion_runs(id),
  provider_id TEXT NOT NULL REFERENCES data_providers(id),
  rights_policy_id TEXT NOT NULL REFERENCES data_rights_policies(id),
  manifest_hash TEXT NOT NULL UNIQUE, as_of TEXT NOT NULL, storage_path TEXT NOT NULL,
  schema_version TEXT NOT NULL);

CREATE TABLE artifact_lineage (
  artifact_id TEXT NOT NULL, source_snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(id),
  inherited_rights_json TEXT NOT NULL, manifest_hash TEXT NOT NULL, expires_at TEXT,
  PRIMARY KEY (artifact_id, source_snapshot_id));

CREATE TABLE strategies (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);

CREATE TABLE strategy_versions (
  id TEXT PRIMARY KEY, strategy_id TEXT NOT NULL REFERENCES strategies(id),
  parent_version_id TEXT REFERENCES strategy_versions(id),
  spec_json TEXT NOT NULL CHECK (json_valid(spec_json)), spec_hash TEXT NOT NULL,
  feature_hash TEXT NOT NULL, model_hash TEXT, risk_policy_id TEXT NOT NULL REFERENCES risk_policies(id),
  status TEXT NOT NULL CHECK (status IN ('candidate','champion','retired','rejected')),
  UNIQUE (strategy_id, spec_hash));
CREATE UNIQUE INDEX ux_one_champion ON strategy_versions(status) WHERE status='champion';

CREATE TABLE risk_policies (
  id TEXT PRIMARY KEY, version INTEGER NOT NULL UNIQUE, limits_json TEXT NOT NULL CHECK (json_valid(limits_json)),
  config_hash TEXT NOT NULL UNIQUE, approved_at TEXT, approved_by TEXT);

CREATE TABLE runs (
  id TEXT PRIMARY KEY, type TEXT NOT NULL CHECK (type IN ('backtest','paper','shadow','scout')),
  strategy_version_id TEXT NOT NULL REFERENCES strategy_versions(id),
  dataset_snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(id),
  code_commit TEXT NOT NULL, env_hash TEXT NOT NULL, seed INTEGER NOT NULL,
  config_hash TEXT NOT NULL, created_at TEXT NOT NULL);

CREATE TABLE signals (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  instrument_id TEXT NOT NULL REFERENCES instruments(id), decision_at TEXT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('BUY','REDUCE','EXIT','HOLD','BLOCKED')),
  score REAL, uncertainty REAL, reason_json TEXT NOT NULL, feature_ref TEXT,
  UNIQUE (run_id, instrument_id, decision_at));

CREATE TABLE risk_decisions (
  id TEXT PRIMARY KEY, signal_id TEXT NOT NULL REFERENCES signals(id),
  policy_id TEXT NOT NULL REFERENCES risk_policies(id),
  permitted INTEGER NOT NULL CHECK (permitted IN (0,1)), reason_codes_json TEXT NOT NULL,
  portfolio_snapshot_id TEXT NOT NULL REFERENCES portfolio_snapshots(id),
  UNIQUE (signal_id, policy_id));

CREATE TABLE orders (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
  risk_decision_id TEXT NOT NULL REFERENCES risk_decisions(id),
  instrument_id TEXT NOT NULL REFERENCES instruments(id),
  idempotency_key TEXT NOT NULL, side TEXT NOT NULL CHECK (side IN ('buy','sell')),
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  status TEXT NOT NULL CHECK (status IN ('proposed','accepted','partially_filled','filled','rejected','cancelled','unfilled')),
  reason_code TEXT, created_at TEXT NOT NULL,
  UNIQUE (run_id, idempotency_key));
CREATE INDEX ix_orders_run_status ON orders(run_id, status);

CREATE TABLE fills (
  id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), execution_ref TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK (quantity > 0), price_paise INTEGER NOT NULL CHECK (price_paise > 0),
  reference_price_paise INTEGER NOT NULL, fee_paise INTEGER NOT NULL CHECK (fee_paise >= 0),
  fee_breakdown_json TEXT NOT NULL, filled_at TEXT NOT NULL, UNIQUE (order_id, execution_ref));

CREATE TABLE ledger_entries (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('opening','fill','fee','split','dividend','delisting','adjustment')),
  instrument_id TEXT REFERENCES instruments(id), shares_delta INTEGER NOT NULL DEFAULT 0,
  cash_delta_paise INTEGER NOT NULL DEFAULT 0, source_id TEXT NOT NULL, idempotency_key TEXT NOT NULL,
  occurred_at TEXT NOT NULL, UNIQUE (run_id, sequence), UNIQUE (run_id, idempotency_key));

CREATE TABLE portfolio_snapshots (
  id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), as_of TEXT NOT NULL,
  cash_paise INTEGER NOT NULL CHECK (cash_paise >= 0), holdings_json TEXT NOT NULL,
  realized_pnl_paise INTEGER NOT NULL, unrealized_pnl_paise INTEGER NOT NULL,
  exposure_paise INTEGER NOT NULL, nav_paise INTEGER NOT NULL, stale INTEGER NOT NULL,
  UNIQUE (run_id, as_of));

CREATE TABLE trade_reviews (
  id TEXT PRIMARY KEY, signal_id TEXT NOT NULL REFERENCES signals(id),
  outcome_available_at TEXT NOT NULL, evidence_json TEXT NOT NULL,
  error_type TEXT NOT NULL, confidence TEXT NOT NULL CHECK (confidence IN ('probable','uncertain','variance')),
  counterfactual INTEGER NOT NULL CHECK (counterfactual IN (0,1)), UNIQUE (signal_id));

CREATE TABLE hypotheses (
  id TEXT PRIMARY KEY, parent_version_id TEXT NOT NULL REFERENCES strategy_versions(id),
  evidence_ids_json TEXT NOT NULL, expected_effect TEXT NOT NULL, proposal_json TEXT NOT NULL,
  state TEXT NOT NULL, created_by TEXT NOT NULL);

CREATE TABLE experiments (
  id TEXT PRIMARY KEY, hypothesis_id TEXT REFERENCES hypotheses(id),
  champion_version_id TEXT NOT NULL REFERENCES strategy_versions(id),
  candidate_version_id TEXT NOT NULL REFERENCES strategy_versions(id),
  protocol_hash TEXT NOT NULL, partitions_json TEXT NOT NULL, state TEXT NOT NULL,
  metrics_json TEXT, artifacts_json TEXT, report_hash TEXT,
  verdict TEXT CHECK (verdict IN ('PASSED','REJECTED','INCONCLUSIVE')), registered_at TEXT);

CREATE TABLE experiment_trials (
  id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id),
  trial_no INTEGER NOT NULL, config_hash TEXT NOT NULL, partition_id TEXT NOT NULL,
  status TEXT NOT NULL, metrics_json TEXT, UNIQUE (experiment_id, trial_no));

CREATE TABLE holdout_access (
  id TEXT PRIMARY KEY, partition_id TEXT NOT NULL, experiment_id TEXT NOT NULL REFERENCES experiments(id),
  accessed_at TEXT NOT NULL, UNIQUE (partition_id, experiment_id));

CREATE TABLE forward_runs (
  id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id),
  frozen_config_hash TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('forward','simulated')),
  started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL, report_hash TEXT);

CREATE TABLE approvals (
  id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id),
  candidate_hash TEXT NOT NULL, report_hash TEXT NOT NULL, risk_policy_hash TEXT NOT NULL,
  reviewer TEXT NOT NULL CHECK (reviewer LIKE 'human:%'),
  decision TEXT NOT NULL CHECK (decision IN ('approve','reject')), reason TEXT NOT NULL, decided_at TEXT NOT NULL,
  UNIQUE (experiment_id, candidate_hash, report_hash, risk_policy_hash));

CREATE TABLE deployment_events (
  id TEXT PRIMARY KEY, approval_id TEXT REFERENCES approvals(id),
  previous_version_id TEXT REFERENCES strategy_versions(id),
  new_version_id TEXT NOT NULL REFERENCES strategy_versions(id),
  actor TEXT NOT NULL, state TEXT NOT NULL, rollback_of TEXT REFERENCES deployment_events(id),
  effective_session TEXT NOT NULL);

CREATE TABLE system_state (
  singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
  state TEXT NOT NULL CHECK (state IN ('RUNNING','PAUSED','RISK_REVIEW','HALTED')),
  reason TEXT, changed_by TEXT NOT NULL, changed_at TEXT NOT NULL);

CREATE TABLE audit_events (
  seq INTEGER PRIMARY KEY, correlation_id TEXT NOT NULL,
  severity TEXT NOT NULL CHECK (severity IN ('info','warning','incident')),
  event_type TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT, at TEXT NOT NULL,
  payload_hash TEXT NOT NULL, prev_hash TEXT NOT NULL);
CREATE INDEX ix_audit_corr ON audit_events(correlation_id);

CREATE TABLE jobs (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued','leased','running','succeeded','failed','cancelled')),
  attempts INTEGER NOT NULL DEFAULT 0, idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL,
  progress REAL, last_error TEXT, lease_owner TEXT, lease_expires_at TEXT,
  UNIQUE (kind, idempotency_key));
CREATE INDEX ix_jobs_status ON jobs(status, lease_expires_at);

CREATE TRIGGER ledger_no_update BEFORE UPDATE ON ledger_entries BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger_entries BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER approval_hashes_match BEFORE INSERT ON approvals
WHEN NOT EXISTS (
  SELECT 1 FROM experiments e
  JOIN strategy_versions v ON v.id = e.candidate_version_id
  JOIN risk_policies p ON p.id = v.risk_policy_id
  WHERE e.id = NEW.experiment_id AND e.state = 'REVIEW_REQUIRED'
    AND v.spec_hash = NEW.candidate_hash AND e.report_hash = NEW.report_hash
    AND p.config_hash = NEW.risk_policy_hash)
BEGIN SELECT RAISE(ABORT,'stale or mismatched approval'); END;
```

## 3. Parquet datasets
| Dataset | Key | Columns |
|---|---|---|
| `market_bars` | snapshot, instrument, session | event_time, available_at, raw OHLC, adjusted_close, volume, flags |
| `universe_membership` | snapshot, instrument, effective_from | effective_to, available_at |
| `corporate_actions` | snapshot, instrument, action_id | type, effective_date, available_at, ratio_or_amount |

## 4. Key invariants
1. Ledger projection equals cash and holdings in every snapshot; cash and shares never negative.
2. An order exists only with a permitting risk decision (service check plus test; SQLite FKs cannot express `permitted=1`).
3. Exactly one champion; it changes only through a deployment event.
4. An approval matches current hashes and is by a human actor.
5. Ledger and audit are append-only; audit rows are hash-chained. Triggers guard against bugs, not against someone editing the file.
6. No credentials in any table.

## 5. Migration, retention, backup
Alembic forward migrations, tested from empty and from the previous release; backup before migrating. Journal and audit are kept indefinitely; raw provider data follows its rights policy. Backup uses the SQLite backup API plus manifests; restore is tested by replaying the ledger and verifying the hash chain.

## 6. Example queries
```sql
-- Why was this instrument not bought?
SELECT s.decision_at, s.action, s.reason_json, r.permitted, r.reason_codes_json
FROM signals s LEFT JOIN risk_decisions r ON r.signal_id = s.id
WHERE s.instrument_id = :instrument ORDER BY s.decision_at DESC;

-- Cash and holdings from the ledger
SELECT instrument_id, SUM(shares_delta) FROM ledger_entries
WHERE run_id = :run AND instrument_id IS NOT NULL GROUP BY instrument_id HAVING SUM(shares_delta) <> 0;
SELECT SUM(cash_delta_paise) FROM ledger_entries WHERE run_id = :run;

-- All trials behind a candidate, failures included
SELECT trial_no, status, metrics_json FROM experiment_trials WHERE experiment_id = :exp ORDER BY trial_no;
```
