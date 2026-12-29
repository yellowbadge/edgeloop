"""M1 tables and append-only triggers."""

from alembic import op

revision = "0001"
down_revision = None

_TABLES = [
    "CREATE TABLE data_providers (id TEXT NOT NULL PRIMARY KEY)",
    """CREATE TABLE data_rights_policies (id TEXT NOT NULL PRIMARY KEY,
       provider_id TEXT NOT NULL REFERENCES data_providers(id), permissions_json TEXT NOT NULL,
       checked_at TEXT)""",
    """CREATE TABLE dataset_snapshots (id TEXT NOT NULL PRIMARY KEY,
       provider_id TEXT NOT NULL REFERENCES data_providers(id),
       rights_policy_id TEXT NOT NULL REFERENCES data_rights_policies(id), kind TEXT NOT NULL,
       as_of TEXT NOT NULL, storage_path TEXT NOT NULL, schema_version TEXT NOT NULL,
       validation_json TEXT NOT NULL, created_at TEXT NOT NULL,
       CONSTRAINT ck_snapshot_kind CHECK (kind IN ('SYNTHETIC','IMPORTED')))""",
    """CREATE TABLE runs (id TEXT NOT NULL PRIMARY KEY, type TEXT NOT NULL, strategy_id TEXT NOT NULL,
       dataset_snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(id), status TEXT NOT NULL,
       code_hash TEXT NOT NULL, env_hash TEXT NOT NULL, config_hash TEXT NOT NULL,
       config_json TEXT NOT NULL, result_hash TEXT NOT NULL, summary_json TEXT NOT NULL,
       created_at TEXT NOT NULL, CONSTRAINT ck_run_type CHECK (type IN ('research')))""",
    """CREATE TABLE artifact_lineage (artifact_id TEXT NOT NULL,
       source_snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(id),
       inherited_rights_json TEXT NOT NULL, PRIMARY KEY (artifact_id, source_snapshot_id))""",
    """CREATE TABLE signals (run_id TEXT NOT NULL REFERENCES runs(id), instrument_id TEXT NOT NULL,
       decision_session TEXT NOT NULL, action TEXT NOT NULL, reason_code TEXT NOT NULL,
       target_shares INTEGER NOT NULL, detail_json TEXT NOT NULL,
       PRIMARY KEY (run_id, instrument_id, decision_session),
       CONSTRAINT ck_signal_action CHECK (action IN ('BUY','REDUCE','EXIT','HOLD','BLOCKED')))""",
    """CREATE TABLE ledger_entries (run_id TEXT NOT NULL REFERENCES runs(id), sequence INTEGER NOT NULL,
       session TEXT NOT NULL, event_type TEXT NOT NULL, instrument_id TEXT,
       shares_delta INTEGER NOT NULL, cash_delta_paise INTEGER NOT NULL,
       receivable_delta_paise INTEGER NOT NULL, idempotency_key TEXT NOT NULL, detail_json TEXT NOT NULL,
       PRIMARY KEY (run_id, sequence), CONSTRAINT uq_ledger_key UNIQUE (run_id, idempotency_key))""",
    """CREATE TABLE portfolio_snapshots (run_id TEXT NOT NULL REFERENCES runs(id), session TEXT NOT NULL,
       cash_paise INTEGER NOT NULL, receivable_paise INTEGER NOT NULL, market_value_paise INTEGER NOT NULL,
       nav_paise INTEGER NOT NULL, stale INTEGER NOT NULL, holdings_json TEXT NOT NULL,
       PRIMARY KEY (run_id, session), CONSTRAINT ck_cash_nonnegative CHECK (cash_paise >= 0))""",
    """CREATE TABLE audit_events (seq INTEGER NOT NULL PRIMARY KEY, event_type TEXT NOT NULL,
       actor TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL, prev_hash TEXT NOT NULL,
       row_hash TEXT NOT NULL)""",
]
_APPEND_ONLY = ("ledger_entries", "audit_events", "signals", "portfolio_snapshots", "runs")
_NAMES = (
    "data_providers",
    "data_rights_policies",
    "dataset_snapshots",
    "runs",
    "artifact_lineage",
    "signals",
    "ledger_entries",
    "portfolio_snapshots",
    "audit_events",
)


def upgrade() -> None:
    for statement in _TABLES:
        op.execute(statement)
    for table in _APPEND_ONLY:
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                "BEGIN SELECT RAISE(ABORT,'append-only'); END"
            )


def downgrade() -> None:
    for table in reversed(_NAMES):
        op.execute(f"DROP TABLE {table}")
