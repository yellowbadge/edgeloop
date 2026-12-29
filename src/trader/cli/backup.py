"""Backup and restore for a data directory.

A backup copies `edgeloop.db` through SQLite's own online backup API (safe even while a
server is reading the live WAL-mode database -- unlike a raw file copy, which can capture
the main file and the `-wal` file in an inconsistent pair) plus the `snapshots/` directory of
immutable dataset files. A restore only replaces files; it never rewrites the ledger's
append-only history, and the caller is expected to verify the audit hash chain afterwards.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from trader.errors import Conflict, NotFound

_MANIFEST_NAME = "manifest.json"
_DB_NAME = "edgeloop.db"
_SNAPSHOTS_NAME = "snapshots"


def backup(data_dir: Path, dest: Path) -> Path:
    """Write a consistent backup of `data_dir` into a new timestamped folder under `dest`."""
    db_path = data_dir / _DB_NAME
    if not db_path.exists():
        raise NotFound(f"no database at {db_path}")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = dest / f"edgeloop-backup-{stamp}"
    out.mkdir(parents=True, exist_ok=False)
    with sqlite3.connect(db_path) as source, sqlite3.connect(out / _DB_NAME) as target:
        source.backup(target)
    snapshots_src = data_dir / _SNAPSHOTS_NAME
    if snapshots_src.exists():
        shutil.copytree(snapshots_src, out / _SNAPSHOTS_NAME)
    manifest = {"created_at": datetime.now(UTC).isoformat(), "source_data_dir": str(data_dir)}
    (out / _MANIFEST_NAME).write_text(json.dumps(manifest, indent=2))
    return out


def restore(backup_dir: Path, target_data_dir: Path, *, force: bool = False) -> None:
    """Replace `target_data_dir`'s database and snapshots with a backup's. Refuses a
    non-empty target unless `force` is given; the caller must have already confirmed no
    server is running against the target."""
    manifest_path = backup_dir / _MANIFEST_NAME
    if not manifest_path.exists():
        raise NotFound(f"{backup_dir} is not an EdgeLoop backup (no {_MANIFEST_NAME})")
    target_data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    existing = [p for p in target_data_dir.iterdir() if p.name != "run"]
    if existing and not force:
        names = ", ".join(p.name for p in existing)
        raise Conflict(f"{target_data_dir} is not empty ({names}); pass --force to overwrite")
    for path in existing:
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    shutil.copy2(backup_dir / _DB_NAME, target_data_dir / _DB_NAME)
    snapshots_src = backup_dir / _SNAPSHOTS_NAME
    if snapshots_src.exists():
        shutil.copytree(snapshots_src, target_data_dir / _SNAPSHOTS_NAME)
