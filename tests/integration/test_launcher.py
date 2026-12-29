"""`edgeloop start/status/stop`'s PID+port lock: duplicate-launch refusal, stale-lock
cleanup, graceful shutdown, and `status`/`stop` reading what `start` wrote -- all against an
isolated tmp_path data directory, never the real one."""

import os
import signal
import sys

import pytest

from trader.cli import launcher
from trader.errors import Conflict, ShutdownTimeout


def _spawn(code: str):
    """A short-lived helper process running `code` (which must install its SIGTERM handler
    before printing anything), for exercising real signal delivery without paying for a full
    `edgeloop start`/uvicorn boot. Blocks until the handler is confirmed installed, so the
    caller's SIGTERM can never race the child's own startup.

    A real `edgeloop start` process's parent is its own shell, which reaps it the instant it
    exits. Here, *this test process* is the parent, so without reaping it ourselves the exited
    child would sit as a zombie -- still visible to `os.kill(pid, 0)` -- and `_is_alive` would
    never see it as gone. A background reaper thread stands in for that real-world parent."""
    import subprocess
    import threading

    proc = subprocess.Popen([sys.executable, "-u", "-c", code], stdout=subprocess.PIPE, text=True)
    proc.stdout.readline()
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc


def test_status_before_any_start_is_not_running(tmp_path):
    assert launcher.read_lock(tmp_path) is None


def test_write_lock_then_read_lock_round_trips(tmp_path):
    lock = launcher.write_lock(tmp_path, pid=os.getpid(), port=8765)
    read = launcher.read_lock(tmp_path)
    assert read == lock
    assert read.pid == os.getpid()
    assert read.port == 8765


def test_a_second_write_lock_while_the_first_is_alive_is_a_conflict(tmp_path):
    launcher.write_lock(tmp_path, pid=os.getpid(), port=8765)
    with pytest.raises(Conflict):
        launcher.write_lock(tmp_path, pid=os.getpid(), port=8766)


def test_a_lock_left_by_a_dead_pid_is_stale_and_is_cleaned_up_on_read(tmp_path):
    dead_pid = 2**30  # exceeds any real PID; os.kill on it always raises ProcessLookupError
    launcher.write_lock(tmp_path, pid=dead_pid, port=8765)
    assert launcher.read_lock(tmp_path) is None
    # the stale lock being gone means a fresh start is allowed, not refused as a duplicate
    launcher.write_lock(tmp_path, pid=os.getpid(), port=8765)


def test_clear_lock_is_idempotent(tmp_path):
    launcher.clear_lock(tmp_path)  # nothing to clear yet -- must not raise
    launcher.write_lock(tmp_path, pid=os.getpid(), port=8765)
    launcher.clear_lock(tmp_path)
    launcher.clear_lock(tmp_path)  # already cleared -- still must not raise
    assert launcher.read_lock(tmp_path) is None


def test_stop_on_a_data_dir_with_nothing_running_is_not_an_error(tmp_path):
    assert launcher.stop(tmp_path) is False


def test_a_lock_whose_identity_no_longer_matches_its_pid_is_treated_as_a_reused_pid(tmp_path):
    lock = launcher.write_lock(tmp_path, pid=os.getpid(), port=8765)
    assert lock.identity  # this process is inspectable, so a real fingerprint was captured
    tampered = tmp_path / "run" / "server.json"
    import json

    raw = json.loads(tampered.read_text())
    raw["identity"] = "some other process entirely"
    tampered.write_text(json.dumps(raw))
    # same live pid, but the fingerprint no longer matches -- must not be reported as running
    assert launcher.read_lock(tmp_path) is None


def test_stop_sends_sigterm_and_waits_for_the_process_to_actually_exit(tmp_path):
    proc = _spawn(
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, lambda *_: exit(0))\n"
        "print('ready')\n"
        "time.sleep(30)\n"
    )
    try:
        launcher.write_lock(tmp_path, pid=proc.pid, port=8765)
        assert launcher.stop(tmp_path, timeout=5.0) is True
        assert proc.wait(timeout=5.0) == 0
        assert launcher.read_lock(tmp_path) is None  # lock was cleared
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_repeated_stop_after_a_clean_exit_is_idempotent(tmp_path):
    proc = _spawn(
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, lambda *_: exit(0))\n"
        "print('ready')\n"
        "time.sleep(30)\n"
    )
    try:
        launcher.write_lock(tmp_path, pid=proc.pid, port=8765)
        assert launcher.stop(tmp_path, timeout=5.0) is True
        assert launcher.stop(tmp_path, timeout=5.0) is False  # nothing left to stop
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_stop_raises_a_truthful_timeout_and_never_escalates_to_sigkill(tmp_path):
    proc = _spawn(
        "import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('ready')\ntime.sleep(30)\n"
    )
    try:
        launcher.write_lock(tmp_path, pid=proc.pid, port=8765)
        with pytest.raises(ShutdownTimeout):
            launcher.stop(tmp_path, timeout=1.0)
        # never escalated to SIGKILL: the process is still alive, and the lock is retained
        # (a truthful nonzero error, not a lie that it stopped)
        assert proc.poll() is None
        assert launcher.read_lock(tmp_path) is not None
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait()


def test_clearing_a_stale_lock_never_removes_a_concurrent_starts_newer_lock(tmp_path):
    """Simulates the race in `stop`: by the time we go to clear the lock for the pid we just
    stopped, a concurrent `start` has already claimed the data directory for a new server.
    Clearing must check the lock still names our pid, or it would strip the new server's
    lock out from under it."""
    old_lock = launcher.write_lock(tmp_path, pid=2**30, port=8765)  # a pid that is now gone
    launcher.clear_lock(tmp_path)
    new_lock = launcher.write_lock(tmp_path, pid=os.getpid(), port=8766)  # concurrent start
    launcher._clear_lock_if_still_ours(tmp_path, old_lock)  # stale call against the old lock
    assert launcher.read_lock(tmp_path) == new_lock  # the new server's lock survived
