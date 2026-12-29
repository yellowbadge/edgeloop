"""M5 Section 1 hardening (independent review of 0a1a3ca), finding 2: bind a trial's registration
to the exact seed and evaluation-config (gates) values it was promised to be judged against, before
any result exists -- the same reasoning already applied to `champion_config_hash`/`policy_hash`/
`window_fingerprint`. `trader.orchestration.integrity.verify_reproducibility` compares these against
the live gates object and the trial's own stored metrics at evaluation time, catching a mismatch
(a swapped gates file, or a `running` row's `seed` edited after the fact) that neither column alone
could have caught before.
"""

from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.execute("ALTER TABLE experiment_events ADD COLUMN seed INTEGER")
    op.execute("ALTER TABLE experiment_events ADD COLUMN gates_hash TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE experiment_events DROP COLUMN gates_hash")
    op.execute("ALTER TABLE experiment_events DROP COLUMN seed")
