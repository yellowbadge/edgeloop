"""The CLI is a thin adapter over PaperService; EL-024 is that strategy change and rollback are
reachable from it (and not only as a bare service call)."""

from pathlib import Path

from typer.testing import CliRunner

from trader.cli.main import app
from trader.data.providers import SyntheticProvider
from trader.orchestration.paper import PaperService
from trader.orchestration.services import Services

STRATEGIES = Path(__file__).resolve().parents[2] / "configs" / "strategies"
runner = CliRunner()


def test_strategy_set_and_rollback_from_the_cli(tmp_path):
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider())
    run = PaperService(services).create_run(snapshot_id, "human:test")
    data_dir = ["--data-dir", str(tmp_path)]

    changed = runner.invoke(
        app,
        [
            *data_dir,
            "paper",
            "strategy-set",
            run,
            str(STRATEGIES / "momentum-trend-v2.yaml"),
            "--reason",
            "try v2",
        ],
    )
    assert changed.exit_code == 0, changed.output
    assert "momentum-trend-v2" in changed.output

    rolled = runner.invoke(app, [*data_dir, "paper", "strategy-rollback", run, "--reason", "undo"])
    assert rolled.exit_code == 0, rolled.output
    assert "momentum-trend-v1" in rolled.output


def test_research_report_from_the_cli(tmp_path):
    services = Services(tmp_path)
    snapshot_id, _ = services.ingest(SyntheticProvider(seed=1))
    data_dir = ["--data-dir", str(tmp_path)]

    result = runner.invoke(app, [*data_dir, "research", "report", snapshot_id, "--seed", "0"])
    assert result.exit_code == 0, result.output
    assert "no_skill" in result.output and "lightgbm_quantile" in result.output
