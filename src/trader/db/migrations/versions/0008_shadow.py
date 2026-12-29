"""M5 Section 2: the shadow engine's own append-only history.

Two new tables, modelled directly on `experiment_events`/`holdout_windows` (migrations 0003/0004)
and the same `_no_update`/`_no_delete` trigger pattern `migrations/0001_m1.py` established for
every other history table in this codebase. A shadow run never writes to `paper_runs`/
`paper_steps`/`paper_ledger` directly -- it drives its own champion and challenger arms through
the ordinary, content-addressed `PaperService.create_run`/`advance` (the same machinery a trial's
own backtest already uses, each arm with its own fresh starting cash), and only records the
resulting per-session NAV/risk-state comparison here, in `shadow_steps`, keyed by its own
`champion_run_id`/`challenger_run_id` rather than any shared or mutable pointer.

Unique indexes, partial (the same idiom migration 0005 used for `experiment_events`):
- `uq_shadow_created`: at most one `created` event per `shadow_run_id` -- `shadow_run_id` is
  itself content-addressed (see `trader.shadow`), so two concurrent `start()` calls for the same
  trial under the same inputs collide on one id and this index makes the loser's insert fail
  closed rather than silently duplicating the row.
- `uq_shadow_closed`: at most one `closed` event per `shadow_run_id` -- once closed, a shadow run
  can still be read, never advanced or closed again.
- `uq_shadow_step_request`: at most one `step` event per `(shadow_run_id, request_id)` where a
  `request_id` was given -- `trader.shadow.advance`'s own idempotency key, so a retried or raced
  advance request with the same id is answered from the first attempt's own recorded result
  rather than advancing twice.
- `uq_shadow_steps_session`: at most one `shadow_steps` row per `(shadow_run_id, session)` -- a
  session can be recorded once, however many times `advance()` is retried over it.
- `uq_shadow_target_request`: at most one `target` event per `(shadow_run_id, request_id)` --
  `advance()` persists its own resolved target session *before* driving either arm, so a crash
  between that persist and the final `step` event resumes toward the exact same target on retry,
  rather than recomputing a (possibly different) one from whatever each arm happened to reach.
"""

from alembic import op

revision = "0008"
down_revision = "0007"

_TABLES = [
    """CREATE TABLE shadow_events (
       seq INTEGER NOT NULL PRIMARY KEY,
       shadow_run_id TEXT NOT NULL,
       trial_id TEXT NOT NULL,
       event TEXT NOT NULL,
       champion_config_hash TEXT,
       challenger_config_hash TEXT,
       champion_run_id TEXT,
       challenger_run_id TEXT,
       policy_hash TEXT,
       gates_hash TEXT,
       dataset_snapshot_id TEXT,
       window_start_session TEXT,
       code_hash TEXT,
       validation_manifest_hash TEXT,
       request_id TEXT,
       sessions_requested INTEGER,
       sessions_completed INTEGER,
       reason TEXT,
       detail_json TEXT,
       actor TEXT NOT NULL,
       at TEXT NOT NULL,
       CONSTRAINT ck_shadow_event CHECK (event IN ('created','target','step','closed')))""",
    """CREATE TABLE shadow_steps (
       seq INTEGER NOT NULL PRIMARY KEY,
       shadow_run_id TEXT NOT NULL,
       session TEXT NOT NULL,
       champion_run_id TEXT NOT NULL,
       challenger_run_id TEXT NOT NULL,
       champion_nav_paise INTEGER NOT NULL,
       challenger_nav_paise INTEGER NOT NULL,
       champion_risk_state TEXT NOT NULL,
       challenger_risk_state TEXT NOT NULL,
       at TEXT NOT NULL,
       CONSTRAINT uq_shadow_steps_session UNIQUE (shadow_run_id, session))""",
]
_NAMES = ("shadow_events", "shadow_steps")
_APPEND_ONLY = _NAMES


def upgrade() -> None:
    for statement in _TABLES:
        op.execute(statement)
    op.execute(
        "CREATE UNIQUE INDEX uq_shadow_created ON shadow_events (shadow_run_id) WHERE event = 'created'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_shadow_closed ON shadow_events (shadow_run_id) WHERE event = 'closed'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_shadow_step_request ON shadow_events (shadow_run_id, request_id) "
        "WHERE event = 'step' AND request_id IS NOT NULL"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_shadow_target_request ON shadow_events (shadow_run_id, request_id) "
        "WHERE event = 'target' AND request_id IS NOT NULL"
    )
    for table in _APPEND_ONLY:
        for verb in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} "
                "BEGIN SELECT RAISE(ABORT,'append-only'); END"
            )


def downgrade() -> None:
    for table in reversed(_NAMES):
        op.execute(f"DROP TABLE {table}")
