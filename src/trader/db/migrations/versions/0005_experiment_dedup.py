"""M5-06: close a real registration race in `trader.experiments.register`.

`is_duplicate` was a plain check-then-insert across two separate statements. Under SQLite's
default DEFERRED transaction mode, two concurrent callers can both complete their SELECT before
either commits its INSERT, so both see "not a duplicate" and both insert a `registered` row for
the same `(generation_id, challenger_config_hash)` -- confirmed by a genuine two-thread race in
`tests/integration/test_learning_loop_crash_recovery.py`. A partial unique index makes the
database itself refuse the second insert, so the race can never produce two trials for the same
hypothesis regardless of how the application-level check interleaves.
"""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX uq_experiment_registered_dedup ON experiment_events "
        "(generation_id, challenger_config_hash) WHERE event = 'registered'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX uq_experiment_registered_dedup")
