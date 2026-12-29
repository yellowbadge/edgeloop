"""Backup and restore, exercised end to end against isolated tmp_path workspaces -- never
the real data directory. A restored copy must carry its synthetic datasets and an intact
audit chain, and restore must refuse to clobber a non-empty target without `--force`."""

import pytest

from trader.cli import backup
from trader.data.providers import SyntheticProvider
from trader.errors import Conflict, NotFound
from trader.journal import audit
from trader.orchestration.services import Services


def test_backup_then_restore_into_a_fresh_workspace_preserves_datasets_and_audit_chain(tmp_path):
    source_dir = tmp_path / "source"
    dest_dir = tmp_path / "backups"
    restored_dir = tmp_path / "restored"
    source_dir.mkdir()

    services = Services(source_dir)
    services.ingest(SyntheticProvider(seed=11))
    before_datasets = {d["id"] for d in services.datasets()}
    with services.engine.connect() as connection:
        before_count = audit.verify_chain(connection)

    out = backup.backup(source_dir, dest_dir)
    assert out.exists()
    assert (out / "edgeloop.db").exists()
    assert (out / "manifest.json").exists()

    backup.restore(out, restored_dir)
    restored = Services(restored_dir)
    after_datasets = {d["id"] for d in restored.datasets()}
    assert after_datasets == before_datasets
    with restored.engine.connect() as connection:
        assert audit.verify_chain(connection) == before_count


def test_backup_of_a_data_dir_with_no_database_is_not_found(tmp_path):
    with pytest.raises(NotFound):
        backup.backup(tmp_path / "empty", tmp_path / "dest")


def test_restore_refuses_a_non_empty_target_without_force(tmp_path):
    source_dir = tmp_path / "source"
    dest_dir = tmp_path / "backups"
    target_dir = tmp_path / "target"
    source_dir.mkdir()

    services = Services(source_dir)
    services.ingest(SyntheticProvider(seed=3))
    out = backup.backup(source_dir, dest_dir)

    target_dir.mkdir()
    Services(target_dir).ingest(SyntheticProvider(seed=5))  # something already lives here
    with pytest.raises(Conflict):
        backup.restore(out, target_dir)

    backup.restore(out, target_dir, force=True)  # --force overwrites it


def test_restore_of_something_that_is_not_a_backup_is_not_found(tmp_path):
    not_a_backup = tmp_path / "not-a-backup"
    not_a_backup.mkdir()
    with pytest.raises(NotFound):
        backup.restore(not_a_backup, tmp_path / "target")
