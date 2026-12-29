"""M4 learning loop: critic findings, the experiment/trial log, and the holdout registry.

All three are append-only event logs, like `job_events` and `order_events`: a trial's lifecycle is
a sequence of rows referencing the same `trial_id`, never an edit to an earlier one.
"""

from alembic import op

revision = "0004"
down_revision = "0003"

_FINDINGS = """CREATE TABLE critic_findings (
    id TEXT NOT NULL PRIMARY KEY,
    paper_run_id TEXT NOT NULL REFERENCES paper_runs(id),
    as_of TEXT NOT NULL,
    category TEXT NOT NULL,
    decision_ids_json TEXT NOT NULL,
    sample_count INTEGER NOT NULL,
    observation TEXT NOT NULL,
    pattern TEXT,
    uncertainty TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CONSTRAINT ck_finding_category CHECK (category IN (
        'forecast_error', 'entry_exit_quality', 'drawdown_concentration', 'regime_sensitivity',
        'missed_opportunity', 'unjustified_no_trade'
    ))
)"""

_EXPERIMENTS = """CREATE TABLE experiment_events (
    seq INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    trial_id TEXT NOT NULL,
    generation_id TEXT NOT NULL,
    event TEXT NOT NULL,
    hypothesis_json TEXT,
    finding_ids_json TEXT,
    dataset_snapshot_id TEXT,
    champion_config_hash TEXT,
    challenger_config_hash TEXT,
    policy_hash TEXT,
    source_revision TEXT,
    window_start TEXT,
    window_end TEXT,
    lineage_key TEXT,
    window_fingerprint TEXT,
    metrics_json TEXT,
    failed_gates_json TEXT,
    reviewed_by TEXT,
    review_note TEXT,
    at TEXT NOT NULL,
    CONSTRAINT ck_experiment_event CHECK (event IN (
        'registered', 'running', 'passed', 'rejected', 'inconclusive', 'abandoned', 'reviewed'
    ))
)"""

_HOLDOUT = """CREATE TABLE holdout_windows (
    seq INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    lineage_key TEXT NOT NULL,
    window_fingerprint TEXT NOT NULL,
    trial_id TEXT NOT NULL,
    generation_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    at TEXT NOT NULL
)"""


_TABLES = (
    (_FINDINGS, "critic_findings"),
    (_EXPERIMENTS, "experiment_events"),
    (_HOLDOUT, "holdout_windows"),
)


def upgrade() -> None:
    for table, name in _TABLES:
        op.execute(table)
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {name}_no_{verb.lower()} BEFORE {verb} ON {name} "
                "BEGIN SELECT RAISE(ABORT,'append-only'); END"
            )


def downgrade() -> None:
    for name in ("critic_findings", "experiment_events", "holdout_windows"):
        op.execute(f"DROP TABLE {name}")
