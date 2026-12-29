"""Local storage location. Data never lives in the repository or a cloud-synced folder."""

from __future__ import annotations

import os
from pathlib import Path

from trader.errors import UnsafeLocation

_SYNCED = ("Desktop", "Documents", "Library/Mobile Documents", "Library/CloudStorage", "Dropbox", "OneDrive")


def assert_safe_data_dir(path: Path, home: Path | None = None) -> Path:
    """Refuse locations that are commonly synced off the machine, or inside a Git checkout."""
    home = (home or Path.home()).resolve()
    resolved = path.expanduser().resolve()
    for name in _SYNCED:
        if resolved.is_relative_to(home / name):
            raise UnsafeLocation(f"{resolved} is inside ~/{name}, which may sync off this machine")
    if any((parent / ".git").exists() for parent in (resolved, *resolved.parents)):
        raise UnsafeLocation(f"{resolved} is inside a Git repository")
    return resolved


def data_dir(override: str | None = None) -> Path:
    raw = override or os.environ.get("EDGELOOP_DATA_DIR") or "~/Library/Application Support/EdgeLoop"
    path = assert_safe_data_dir(Path(raw))
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path
