"""`edgeloop status`/`stop` through the actual CLI surface, against an isolated tmp_path data
directory. `start` itself blocks on `uvicorn.run` and is exercised as a real subprocess
instead -- see the release verification notes, not CliRunner."""

import os

from typer.testing import CliRunner

from trader.cli import launcher
from trader.cli.main import app

runner = CliRunner()


def test_status_reports_not_running_before_any_start(tmp_path):
    result = runner.invoke(app, ["--data-dir", str(tmp_path), "status"])
    assert result.exit_code == 0, result.output
    assert "not running" in result.output


def test_status_reports_pid_and_port_once_a_lock_exists(tmp_path):
    launcher.write_lock(tmp_path, pid=os.getpid(), port=8765)
    result = runner.invoke(app, ["--data-dir", str(tmp_path), "status"])
    assert result.exit_code == 0, result.output
    assert f"pid {os.getpid()}" in result.output
    assert "port 8765" in result.output


def test_stop_with_nothing_running_is_not_an_error(tmp_path):
    result = runner.invoke(app, ["--data-dir", str(tmp_path), "stop"])
    assert result.exit_code == 0, result.output
    assert "not running" in result.output
