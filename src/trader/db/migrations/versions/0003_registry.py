"""M3 model/version registry. Append-only, like every other history table."""

from alembic import op

revision = "0003"
down_revision = "0002"

_TABLE = """CREATE TABLE model_versions (
    id TEXT NOT NULL PRIMARY KEY,
    kind TEXT NOT NULL,
    dataset_snapshot_id TEXT NOT NULL REFERENCES dataset_snapshots(id),
    feature_manifest_hash TEXT NOT NULL,
    split_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    artifact_format TEXT NOT NULL,
    artifact_text TEXT NOT NULL,
    artifact_hash TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    metrics_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CONSTRAINT ck_model_kind CHECK (kind IN ('no_skill', 'rule_based', 'ridge', 'lightgbm_quantile')),
    CONSTRAINT ck_artifact_format CHECK (artifact_format IN ('none', 'json', 'lightgbm_text'))
)"""


def upgrade() -> None:
    op.execute(_TABLE)
    for verb in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER model_versions_no_{verb.lower()} BEFORE {verb} ON model_versions "
            "BEGIN SELECT RAISE(ABORT,'append-only'); END"
        )


def downgrade() -> None:
    op.execute("DROP TABLE model_versions")
