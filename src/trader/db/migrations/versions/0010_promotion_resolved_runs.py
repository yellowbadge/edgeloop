"""M5-03 hardening (founder review, 2026-12-28): bind a promotion's own `*_champion_config_hash` to
the exact `paper_runs` row it was computed from, not only to the hash string.

Four new nullable columns on `promotion_events`, same ALTER-TABLE idiom as migration 0007. Without
these, `trader.promotion.resolve_champion_strategy` had no way to turn a promoted config hash back
into an actual `StrategyConfig` to run -- and `rollback()`'s own "prior" value, for the very first
promotion, had nothing to resolve to but `null`. Now every promotion's `new_champion_config_hash` and
`prior_champion_config_hash` each carry their own `(run_id, shadow_run_id)` pair: the shadow run whose
per-arm database (`shadow/<shadow_run_id>/champion|challenger/`) holds the exact `paper_runs` row that
`StrategyConfig` was content-addressed from. For the very first promotion, `prior_resolved_run_id` is
that same shadow run's own `champion_run_id` -- the baseline champion's own already-existing arm run,
never null.
"""

from alembic import op

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    for column in (
        "new_resolved_run_id",
        "new_resolved_shadow_run_id",
        "prior_resolved_run_id",
        "prior_resolved_shadow_run_id",
    ):
        op.execute(f"ALTER TABLE promotion_events ADD COLUMN {column} TEXT")


def downgrade() -> None:
    for column in (
        "prior_resolved_shadow_run_id",
        "prior_resolved_run_id",
        "new_resolved_shadow_run_id",
        "new_resolved_run_id",
    ):
        op.execute(f"ALTER TABLE promotion_events DROP COLUMN {column}")
