"""SQLAlchemy view of the M1 tables. The Alembic migrations are authoritative; a test compares them."""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()


def _text(name: str, *args: object, null: bool = False, pk: bool = False) -> Column[str]:
    return Column(name, Text, *args, nullable=null, primary_key=pk)  # type: ignore[arg-type]


providers = Table("data_providers", metadata, _text("id", pk=True))

rights_policies = Table(
    "data_rights_policies",
    metadata,
    _text("id", pk=True),
    _text("provider_id", ForeignKey("data_providers.id")),
    _text("permissions_json"),
    _text("checked_at", null=True),
)

snapshots = Table(
    "dataset_snapshots",
    metadata,
    _text("id", pk=True),
    _text("provider_id", ForeignKey("data_providers.id")),
    _text("rights_policy_id", ForeignKey("data_rights_policies.id")),
    _text("kind"),
    _text("as_of"),
    _text("storage_path"),
    _text("schema_version"),
    _text("validation_json"),
    _text("created_at"),
    CheckConstraint("kind IN ('SYNTHETIC','IMPORTED')", name="ck_snapshot_kind"),
)

runs = Table(
    "runs",
    metadata,
    _text("id", pk=True),
    _text("type"),
    _text("strategy_id"),
    _text("dataset_snapshot_id", ForeignKey("dataset_snapshots.id")),
    _text("status"),
    _text("code_hash"),
    _text("env_hash"),
    _text("config_hash"),
    _text("config_json"),
    _text("result_hash"),
    _text("summary_json"),
    _text("created_at"),
    CheckConstraint("type IN ('research')", name="ck_run_type"),
)

lineage = Table(
    "artifact_lineage",
    metadata,
    _text("artifact_id", pk=True),
    _text("source_snapshot_id", ForeignKey("dataset_snapshots.id"), pk=True),
    _text("inherited_rights_json"),
)

signals = Table(
    "signals",
    metadata,
    _text("run_id", ForeignKey("runs.id"), pk=True),
    _text("instrument_id", pk=True),
    _text("decision_session", pk=True),
    _text("action"),
    _text("reason_code"),
    Column("target_shares", Integer, nullable=False),
    _text("detail_json"),
    CheckConstraint("action IN ('BUY','REDUCE','EXIT','HOLD','BLOCKED')", name="ck_signal_action"),
)

ledger_entries = Table(
    "ledger_entries",
    metadata,
    _text("run_id", ForeignKey("runs.id"), pk=True),
    Column("sequence", Integer, primary_key=True),
    _text("session"),
    _text("event_type"),
    _text("instrument_id", null=True),
    Column("shares_delta", Integer, nullable=False),
    Column("cash_delta_paise", Integer, nullable=False),
    Column("receivable_delta_paise", Integer, nullable=False),
    _text("idempotency_key"),
    _text("detail_json"),
    UniqueConstraint("run_id", "idempotency_key", name="uq_ledger_key"),
)

portfolio_snapshots = Table(
    "portfolio_snapshots",
    metadata,
    _text("run_id", ForeignKey("runs.id"), pk=True),
    _text("session", pk=True),
    Column("cash_paise", Integer, nullable=False),
    Column("receivable_paise", Integer, nullable=False),
    Column("market_value_paise", Integer, nullable=False),
    Column("nav_paise", Integer, nullable=False),
    Column("stale", Integer, nullable=False),
    _text("holdings_json"),
    CheckConstraint("cash_paise >= 0", name="ck_cash_nonnegative"),
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    _text("event_type"),
    _text("actor"),
    _text("reason"),
    _text("at"),
    _text("prev_hash"),
    _text("row_hash"),
)


# M2 paper tables (columns only; constraints and triggers live in migration 0002).

paper_runs = Table(
    "paper_runs",
    metadata,
    Column("id", Text, primary_key=True),
    Column("dataset_snapshot_id", Text, nullable=False),
    Column("start_session", Text, nullable=False),
    Column("config_json", Text, nullable=False),
    Column("config_hash", Text, nullable=False),
    Column("policy_hash", Text, nullable=False),
    Column("code_hash", Text, nullable=False),
    Column("env_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)

paper_steps = Table(
    "paper_steps",
    metadata,
    Column("run_id", Text, primary_key=True),
    Column("session", Text, primary_key=True),
    Column("at", Text, nullable=False),
)

paper_ledger = Table(
    "paper_ledger",
    metadata,
    Column("run_id", Text, primary_key=True),
    Column("sequence", Integer, primary_key=True),
    Column("session", Text, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("instrument_id", Text),
    Column("shares_delta", Integer, nullable=False),
    Column("cash_delta_paise", Integer, nullable=False),
    Column("receivable_delta_paise", Integer, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("detail_json", Text, nullable=False),
)

paper_orders = Table(
    "paper_orders",
    metadata,
    Column("order_id", Text, primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("decision_id", Text, nullable=False),
    Column("instrument_id", Text, nullable=False),
    Column("side", Text, nullable=False),
    Column("quantity", Integer, nullable=False),
    Column("price_paise", Integer, nullable=False),
    Column("adv_paise", Integer, nullable=False),
    Column("priority", Integer, nullable=False),
    Column("created_session", Text, nullable=False),
    Column("expires_session", Text, nullable=False),
)

order_events = Table(
    "order_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("order_id", Text, nullable=False),
    Column("session", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("remaining", Integer, nullable=False),
    Column("filled", Integer, nullable=False),
    Column("price_paise", Integer),
    Column("reason", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("at", Text, nullable=False),
)

decisions = Table(
    "decisions",
    metadata,
    Column("decision_id", Text, primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("instrument_id", Text, nullable=False),
    Column("session", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("reason_code", Text, nullable=False),
    Column("rank", Integer),
    Column("current_shares", Integer, nullable=False),
    Column("target_shares", Integer, nullable=False),
    Column("requested", Integer, nullable=False),
    Column("approved", Integer, nullable=False),
    Column("risk_outcome", Text, nullable=False),
    Column("risk_codes_json", Text, nullable=False),
    Column("detail_json", Text, nullable=False),
)

decision_outcomes = Table(
    "decision_outcomes",
    metadata,
    Column("decision_id", Text, primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("recorded_session", Text, nullable=False),
    Column("available_at", Text, nullable=False),
    Column("forward_return", Float, nullable=False),
)

paper_valuations = Table(
    "paper_valuations",
    metadata,
    Column("run_id", Text, primary_key=True),
    Column("session", Text, primary_key=True),
    Column("cash_paise", Integer, nullable=False),
    Column("receivable_paise", Integer, nullable=False),
    Column("market_value_paise", Integer, nullable=False),
    Column("nav_paise", Integer, nullable=False),
    Column("peak_paise", Integer, nullable=False),
    Column("drawdown", Float, nullable=False),
    Column("daily_return", Float),
    Column("stale", Integer, nullable=False),
    Column("holdings_json", Text, nullable=False),
    Column("marks_json", Text, nullable=False),
    Column("risk_seq", Integer, nullable=False),
)

risk_events = Table(
    "risk_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    Column("run_id", Text),
    Column("session", Text),
    Column("from_state", Text, nullable=False),
    Column("to_state", Text, nullable=False),
    Column("code", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("rebaseline", Integer, nullable=False),
    Column("at", Text, nullable=False),
)

config_events = Table(
    "config_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    Column("run_id", Text, nullable=False),
    Column("strategy_json", Text, nullable=False),
    Column("actor", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("at", Text, nullable=False),
)

job_events = Table(
    "job_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    Column("job_id", Text, nullable=False),
    Column("run_id", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("requested", Integer, nullable=False),
    Column("completed", Integer, nullable=False),
    Column("message", Text, nullable=False),
    Column("at", Text, nullable=False),
)

write_lock = Table(
    "write_lock",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("n", Integer, nullable=False),
)

model_versions = Table(
    "model_versions",
    metadata,
    _text("id", pk=True),
    _text("kind"),
    _text("dataset_snapshot_id", ForeignKey("dataset_snapshots.id")),
    _text("feature_manifest_hash"),
    _text("split_hash"),
    _text("config_json"),
    _text("config_hash"),
    _text("source_revision"),
    _text("artifact_format"),
    _text("artifact_text"),
    _text("artifact_hash"),
    _text("metrics_json"),
    _text("metrics_hash"),
    _text("created_at"),
    CheckConstraint("kind IN ('no_skill','rule_based','ridge','lightgbm_quantile')", name="ck_model_kind"),
    CheckConstraint("artifact_format IN ('none','json','lightgbm_text')", name="ck_artifact_format"),
)

critic_findings = Table(
    "critic_findings",
    metadata,
    _text("id", pk=True),
    _text("paper_run_id", ForeignKey("paper_runs.id")),
    _text("as_of"),
    _text("category"),
    _text("decision_ids_json"),
    Column("sample_count", Integer, nullable=False),
    _text("observation"),
    _text("pattern", null=True),
    _text("uncertainty"),
    _text("created_at"),
    CheckConstraint(
        "category IN ('forecast_error','entry_exit_quality','drawdown_concentration',"
        "'regime_sensitivity','missed_opportunity','unjustified_no_trade')",
        name="ck_finding_category",
    ),
)

experiment_events = Table(
    "experiment_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    _text("trial_id"),
    _text("generation_id"),
    _text("event"),
    _text("hypothesis_json", null=True),
    _text("finding_ids_json", null=True),
    _text("dataset_snapshot_id", null=True),
    _text("champion_config_hash", null=True),
    _text("challenger_config_hash", null=True),
    _text("policy_hash", null=True),
    _text("source_revision", null=True),
    _text("window_start", null=True),
    _text("window_end", null=True),
    _text("lineage_key", null=True),
    _text("window_fingerprint", null=True),
    _text("metrics_json", null=True),
    _text("failed_gates_json", null=True),
    _text("reviewed_by", null=True),
    _text("review_note", null=True),
    _text("at"),
    # Added by migration 0007 via ALTER TABLE ADD COLUMN, which always appends in SQLite -- these
    # two columns must stay last here to match the physical column order a fresh `migrate()` run
    # produces (tests/integration/test_services_db_api.py checks this).
    Column("seed", Integer, nullable=True),
    _text("gates_hash", null=True),
    CheckConstraint(
        "event IN ('registered','running','passed','rejected','inconclusive','abandoned','reviewed')",
        name="ck_experiment_event",
    ),
)

holdout_windows = Table(
    "holdout_windows",
    metadata,
    Column("seq", Integer, primary_key=True),
    _text("lineage_key"),
    _text("window_fingerprint"),
    _text("trial_id"),
    _text("generation_id"),
    _text("outcome"),
    _text("at"),
    _text("champion_config_hash", null=True),
    _text("window_start", null=True),
    _text("window_end", null=True),
)

generation_seals = Table(
    "generation_seals",
    metadata,
    Column("generation_id", Text, primary_key=True),
    _text("sealed_at"),
)

# M5 Section 2 (migration 0008): the shadow engine's own append-only history. See that migration's
# own docstring for the unique indexes (partial, so not represented here --
# `test_db_schema_matches_migrations` compares columns, not indexes).
shadow_events = Table(
    "shadow_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    _text("shadow_run_id"),
    _text("trial_id"),
    _text("event"),
    _text("champion_config_hash", null=True),
    _text("challenger_config_hash", null=True),
    _text("champion_run_id", null=True),
    _text("challenger_run_id", null=True),
    _text("policy_hash", null=True),
    _text("gates_hash", null=True),
    _text("dataset_snapshot_id", null=True),
    _text("window_start_session", null=True),
    _text("code_hash", null=True),
    _text("validation_manifest_hash", null=True),
    _text("request_id", null=True),
    Column("sessions_requested", Integer, nullable=True),
    Column("sessions_completed", Integer, nullable=True),
    _text("reason", null=True),
    _text("detail_json", null=True),
    _text("actor"),
    _text("at"),
    CheckConstraint("event IN ('created','target','step','closed')", name="ck_shadow_event"),
)

shadow_steps = Table(
    "shadow_steps",
    metadata,
    Column("seq", Integer, primary_key=True),
    _text("shadow_run_id"),
    _text("session"),
    _text("champion_run_id"),
    _text("challenger_run_id"),
    Column("champion_nav_paise", Integer, nullable=False),
    Column("challenger_nav_paise", Integer, nullable=False),
    _text("champion_risk_state"),
    _text("challenger_risk_state"),
    _text("at"),
    UniqueConstraint("shadow_run_id", "session", name="uq_shadow_steps_session"),
)

# M5-03/M5-04 (migration 0009): one linear, append-only promotion history. An 'approved' event
# binds a human's explicit sign-off to a shadow run's own exact, re-verified hashes; a
# 'rolled_back' event reverts the most recent 'approved' one back to its own recorded prior
# champion, as a new row -- never an edit or delete of the row it reverses. The active champion
# config hash is always `new_champion_config_hash` of the latest row (if any).
promotion_events = Table(
    "promotion_events",
    metadata,
    Column("seq", Integer, primary_key=True),
    _text("promotion_id"),
    _text("event"),
    _text("shadow_run_id"),
    _text("trial_id"),
    _text("prior_champion_config_hash", null=True),
    _text("new_champion_config_hash", null=True),
    _text("policy_hash", null=True),
    _text("gates_hash", null=True),
    _text("dataset_snapshot_id", null=True),
    _text("validation_manifest_hash", null=True),
    _text("reviewed_by"),
    _text("note", null=True),
    _text("at"),
    CheckConstraint("event IN ('approved','rolled_back')", name="ck_promotion_event"),
    # Added by migration 0010 via ALTER TABLE ADD COLUMN, which always appends in SQLite -- these
    # four columns must stay last here to match the physical column order a fresh `migrate()` run
    # produces (tests/integration/test_services_db_api.py checks this). Together they let
    # `trader.promotion.resolve_champion_strategy` resolve a promotion's own `*_champion_config_hash`
    # to the exact `paper_runs` row (and the shadow run whose per-arm database holds it) that was
    # built from that exact `StrategyConfig` -- never null, even for the very first promotion's own
    # "prior" (the baseline champion's own arm run from that same shadow run).
    _text("new_resolved_run_id", null=True),
    _text("new_resolved_shadow_run_id", null=True),
    _text("prior_resolved_run_id", null=True),
    _text("prior_resolved_shadow_run_id", null=True),
)
