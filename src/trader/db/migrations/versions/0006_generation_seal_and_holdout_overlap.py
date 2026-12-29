"""M5 Section 1 remediation: seal a generation's registered family before evaluation, enforce at
most one terminal verdict per trial at the database level, and give the holdout registry enough
columns to detect an *overlapping* window under a *different* lineage alias, not only an exact
(lineage_key, window_fingerprint) match.

- `generation_seals`: one row per generation once `evaluate_generation` first judges it.
  `trader.experiments.register` refuses any further registration against a sealed generation_id
  (`GenerationSealed`), so Holm's family is locked before any trial outcome is known.
- `uq_experiment_terminal_verdict`: a trial can have at most one of `passed`/`rejected`/
  `inconclusive` ever recorded against it -- a second attempt fails closed at the database level
  rather than relying solely on `evaluate_generation`'s own already-judged check.
- `holdout_windows` gains `champion_config_hash`, `window_start` and `window_end` so
  `trader.experiments.window_reused` can check for a date-range *overlap* (not only an identical
  fingerprint) and can also catch the same champion lineage being re-tried under a *different*
  caller-chosen `lineage_key` -- binding reuse detection to a stable identity, not a free-text alias.
"""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute(
        "CREATE TABLE generation_seals (generation_id TEXT NOT NULL PRIMARY KEY, sealed_at TEXT NOT NULL)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_experiment_terminal_verdict ON experiment_events "
        "(trial_id) WHERE event IN ('passed', 'rejected', 'inconclusive')"
    )
    op.execute("ALTER TABLE holdout_windows ADD COLUMN champion_config_hash TEXT")
    op.execute("ALTER TABLE holdout_windows ADD COLUMN window_start TEXT")
    op.execute("ALTER TABLE holdout_windows ADD COLUMN window_end TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE holdout_windows DROP COLUMN window_end")
    op.execute("ALTER TABLE holdout_windows DROP COLUMN window_start")
    op.execute("ALTER TABLE holdout_windows DROP COLUMN champion_config_hash")
    op.execute("DROP INDEX uq_experiment_terminal_verdict")
    op.execute("DROP TABLE generation_seals")
