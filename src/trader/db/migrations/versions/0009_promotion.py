"""M5-03/M5-04: human-approved promotion of a shadow run's challenger to champion, and rollback.

One new table, `promotion_events`, modelled on `shadow_events` (migration 0008): append-only
(the same `_no_update`/`_no_delete` trigger pattern every history table in this codebase uses),
with a linear history rather than a mutable "current champion" row -- the active champion config
hash is always `new_champion_config_hash` of the latest event (`trader.promotion.
current_champion_config_hash`), so promoting and rolling back are both just appending one more
row, never an UPDATE to a pointer.

Unique indexes, partial (the same idiom migrations 0005/0008 use):
- `uq_promotion_approved`: at most one 'approved' event per `shadow_run_id` -- a shadow run can be
  promoted once; a second `approve()` call for the same run is a duplicate, refused before this
  index is ever reached (`trader.promotion.approve`), with this index as the race-safe backstop.
- `uq_promotion_rolled_back`: at most one 'rolled_back' event per `promotion_id` -- a promotion
  can be rolled back once; rolling it back again is refused the same way.
"""

from alembic import op

revision = "0009"
down_revision = "0008"

_TABLE = """CREATE TABLE promotion_events (
   seq INTEGER NOT NULL PRIMARY KEY,
   promotion_id TEXT NOT NULL,
   event TEXT NOT NULL,
   shadow_run_id TEXT NOT NULL,
   trial_id TEXT NOT NULL,
   prior_champion_config_hash TEXT,
   new_champion_config_hash TEXT,
   policy_hash TEXT,
   gates_hash TEXT,
   dataset_snapshot_id TEXT,
   validation_manifest_hash TEXT,
   reviewed_by TEXT NOT NULL,
   note TEXT,
   at TEXT NOT NULL,
   CONSTRAINT ck_promotion_event CHECK (event IN ('approved','rolled_back')))"""
_NAME = "promotion_events"


def upgrade() -> None:
    op.execute(_TABLE)
    op.execute(
        "CREATE UNIQUE INDEX uq_promotion_approved ON promotion_events (shadow_run_id) "
        "WHERE event = 'approved'"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_promotion_rolled_back ON promotion_events (promotion_id) "
        "WHERE event = 'rolled_back'"
    )
    for verb in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER {_NAME}_no_{verb.lower()} BEFORE {verb} ON {_NAME} "
            "BEGIN SELECT RAISE(ABORT,'append-only'); END"
        )


def downgrade() -> None:
    op.execute(f"DROP TABLE {_NAME}")
