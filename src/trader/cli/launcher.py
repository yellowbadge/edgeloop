"""Local server lifecycle for `edgeloop start/status/stop`.

`start` writes a PID+port lock file under `<data_dir>/run/server.json`, so `status` and `stop`
in another terminal can read what a running `start` wrote, and a second `start` against the
same data directory refuses instead of racing it for the same SQLite database.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from trader.errors import Conflict, ShutdownTimeout

_LOCK_NAME = "server.json"


@dataclass(frozen=True)
class ServerLock:
    pid: int
    port: int
    started_at: str
    identity: str = ""


def _lock_path(data_dir: Path) -> Path:
    run_dir = data_dir / "run"
    run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return run_dir / _LOCK_NAME


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else on this machine -- treat as alive
    return True


def _process_identity(pid: int) -> str:
    """A fingerprint of the process at `pid`: its exact start time plus executable name.

    Used to tell the process we locked apart from some unrelated process that the OS later
    assigned the same pid -- pid reuse is otherwise indistinguishable from the original still
    running. Empty if the process is gone or `ps` cannot be consulted (never raises)."""
    try:
        result = subprocess.run(
            ["ps", "-o", "lstart=,comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip()


def read_lock(data_dir: Path) -> ServerLock | None:
    """The live lock, or None. A lock is stale -- and is removed here rather than reported as
    running -- if its pid is dead (a crash, `kill -9`, a reboot), or if its pid is alive but no
    longer identifies the process the lock was written for (the pid was reused)."""
    path = _lock_path(data_dir)
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
        lock = ServerLock(
            pid=int(raw["pid"]),
            port=int(raw["port"]),
            started_at=str(raw["started_at"]),
            identity=str(raw.get("identity", "")),
        )
    except (json.JSONDecodeError, KeyError, ValueError, OSError):
        path.unlink(missing_ok=True)
        return None
    if not _is_alive(lock.pid):
        path.unlink(missing_ok=True)
        return None
    if lock.identity and _process_identity(lock.pid) != lock.identity:
        path.unlink(missing_ok=True)
        return None
    return lock


def write_lock(data_dir: Path, pid: int, port: int) -> ServerLock:
    existing = read_lock(data_dir)
    if existing is not None:
        raise Conflict(
            f"EdgeLoop is already running (pid {existing.pid}, port {existing.port}); "
            "see `edgeloop status` or `edgeloop stop`"
        )
    lock = ServerLock(
        pid=pid, port=port, started_at=datetime.now(UTC).isoformat(), identity=_process_identity(pid)
    )
    _lock_path(data_dir).write_text(json.dumps(lock.__dict__))
    return lock


def clear_lock(data_dir: Path) -> None:
    _lock_path(data_dir).unlink(missing_ok=True)


def _clear_lock_if_still_ours(data_dir: Path, expected: ServerLock) -> None:
    """Remove the lock file only if it still names the pid we stopped. Between us confirming
    that pid's exit and reaching this point, a concurrent `start` may already have written a
    fresh lock for a new server; deleting unconditionally would strip that new server's lock
    out from under it."""
    path = _lock_path(data_dir)
    try:
        raw = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return
    if int(raw.get("pid", -1)) == expected.pid:
        path.unlink(missing_ok=True)


def stop(data_dir: Path, timeout: float = 10.0) -> bool:
    """Ask a running server to shut down and wait for it to actually exit.

    Sends SIGTERM once -- uvicorn treats it like Ctrl-C and shuts down gracefully, finishing
    in-flight requests and closing the DB connection cleanly -- then polls for exit against a
    monotonic deadline. Never escalates to SIGKILL: if the process outlives `timeout`, the lock
    is left in place (it may still be shutting down, or may be stuck) and `ShutdownTimeout` is
    raised so the caller is told the truth rather than a false success.

    Returns False if nothing was running (idempotent: calling `stop` twice, or on a data
    directory with no server, is not an error).
    """
    lock = read_lock(data_dir)
    if lock is None:
        return False

    try:
        os.kill(lock.pid, signal.SIGTERM)
    except ProcessLookupError:
        _clear_lock_if_still_ours(data_dir, lock)
        return True
    except PermissionError as exc:
        raise Conflict(
            f"cannot signal pid {lock.pid}: owned by another user. The lock may belong to an "
            "unrelated process that reused this pid -- check it manually, then retry"
        ) from exc

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _is_alive(lock.pid):
            _clear_lock_if_still_ours(data_dir, lock)
            return True
        time.sleep(0.2)

    if not _is_alive(lock.pid):
        _clear_lock_if_still_ours(data_dir, lock)
        return True

    raise ShutdownTimeout(
        f"pid {lock.pid} did not exit within {timeout}s of SIGTERM; still holding the lock. "
        "Not escalating to SIGKILL -- check the process manually, then retry `edgeloop stop`"
    )
