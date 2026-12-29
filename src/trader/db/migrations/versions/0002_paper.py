"""M2 paper-trading tables. Orders, state and configuration are append-only event logs."""

from alembic import op

revision = "0002"
down_revision = "0001"

_RUN = "run_id TEXT NOT NULL REFERENCES paper_runs(id)"
_TABLES = {
    "paper_runs": """id TEXT NOT NULL PRIMARY KEY,
        dataset_snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(id), start_session TEXT NOT NULL,
        config_json TEXT NOT NULL, config_hash TEXT NOT NULL, policy_hash TEXT NOT NULL,
        code_hash TEXT NOT NULL, env_hash TEXT NOT NULL, created_at TEXT NOT NULL""",
    "paper_steps": f"{_RUN}, session TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (run_id, session)",
    "paper_ledger": f"""{_RUN}, sequence INTEGER NOT NULL, session TEXT NOT NULL, event_type TEXT NOT NULL,
        instrument_id TEXT, shares_delta INTEGER NOT NULL, cash_delta_paise INTEGER NOT NULL,
        receivable_delta_paise INTEGER NOT NULL, idempotency_key TEXT NOT NULL, detail_json TEXT NOT NULL,
        PRIMARY KEY (run_id, sequence), CONSTRAINT uq_paper_ledger_key UNIQUE (run_id, idempotency_key)""",
    "paper_orders": f"""order_id TEXT NOT NULL PRIMARY KEY, {_RUN}, decision_id TEXT NOT NULL,
        instrument_id TEXT NOT NULL, side TEXT NOT NULL, quantity INTEGER NOT NULL,
        price_paise INTEGER NOT NULL, adv_paise INTEGER NOT NULL, priority INTEGER NOT NULL,
        created_session TEXT NOT NULL, expires_session TEXT NOT NULL,
        CONSTRAINT ck_order_side CHECK (side IN ('buy','sell')),
        CONSTRAINT ck_order_quantity CHECK (quantity > 0)""",
    "order_events": f"""seq INTEGER NOT NULL PRIMARY KEY, {_RUN},
        order_id TEXT NOT NULL REFERENCES paper_orders(order_id), session TEXT NOT NULL, status TEXT NOT NULL,
        remaining INTEGER NOT NULL, filled INTEGER NOT NULL, price_paise INTEGER, reason TEXT NOT NULL,
        actor TEXT NOT NULL, at TEXT NOT NULL,
        CONSTRAINT ck_order_status CHECK (status IN
        ('SUBMITTED','ACCEPTED','REJECTED','PARTIALLY_FILLED','FILLED','CANCELLED','EXPIRED'))""",
    "decisions": f"""decision_id TEXT NOT NULL PRIMARY KEY, {_RUN}, instrument_id TEXT NOT NULL,
        session TEXT NOT NULL, action TEXT NOT NULL, reason_code TEXT NOT NULL, rank INTEGER,
        current_shares INTEGER NOT NULL, target_shares INTEGER NOT NULL, requested INTEGER NOT NULL,
        approved INTEGER NOT NULL, risk_outcome TEXT NOT NULL, risk_codes_json TEXT NOT NULL,
        detail_json TEXT NOT NULL""",
    "decision_outcomes": f"""decision_id TEXT NOT NULL PRIMARY KEY REFERENCES decisions(decision_id),
        {_RUN}, recorded_session TEXT NOT NULL, available_at TEXT NOT NULL, forward_return REAL NOT NULL""",
    "paper_valuations": f"""{_RUN}, session TEXT NOT NULL, cash_paise INTEGER NOT NULL,
        receivable_paise INTEGER NOT NULL, market_value_paise INTEGER NOT NULL, nav_paise INTEGER NOT NULL,
        peak_paise INTEGER NOT NULL, drawdown REAL NOT NULL, daily_return REAL, stale INTEGER NOT NULL,
        holdings_json TEXT NOT NULL, marks_json TEXT NOT NULL, risk_seq INTEGER NOT NULL,
        PRIMARY KEY (run_id, session), CONSTRAINT ck_paper_cash CHECK (cash_paise >= 0)""",
    "risk_events": """seq INTEGER NOT NULL PRIMARY KEY, run_id TEXT, session TEXT, from_state TEXT NOT NULL,
        to_state TEXT NOT NULL, code TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL,
        rebaseline INTEGER NOT NULL, at TEXT NOT NULL""",
    "config_events": f"""seq INTEGER NOT NULL PRIMARY KEY, {_RUN}, strategy_json TEXT NOT NULL,
        actor TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL""",
    "job_events": f"""seq INTEGER NOT NULL PRIMARY KEY, job_id TEXT NOT NULL, {_RUN}, status TEXT NOT NULL,
        requested INTEGER NOT NULL, completed INTEGER NOT NULL, message TEXT NOT NULL, at TEXT NOT NULL""",
}


def upgrade() -> None:
    for name, body in _TABLES.items():
        op.execute(f"CREATE TABLE {name} ({body})")
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {name}_no_{verb.lower()} BEFORE {verb} ON {name} "
                "BEGIN SELECT RAISE(ABORT,'append-only'); END"
            )
    # The one mutable row: updating it first takes SQLite's write lock for a whole paper transaction.
    op.execute("CREATE TABLE write_lock (id INTEGER NOT NULL PRIMARY KEY, n INTEGER NOT NULL)")
    op.execute("INSERT INTO write_lock VALUES (1, 0)")


def downgrade() -> None:
    op.execute("DROP TABLE write_lock")
    for name in reversed(list(_TABLES)):
        op.execute(f"DROP TABLE {name}")
