"""Run the synthetic demonstration twice in separate empty stores and require identical results."""

import tempfile
from pathlib import Path

from trader.data.providers import SyntheticProvider
from trader.orchestration.paper import PaperService
from trader.orchestration.paper_views import PaperViews
from trader.orchestration.services import Services
from trader.signals.baseline import StrategyConfig


def fingerprint(directory: Path) -> dict[str, str]:
    services = Services(directory)
    snapshot_id, _ = services.ingest(SyntheticProvider())
    run = services.run(services.replay(snapshot_id, StrategyConfig()))
    paper = PaperService(services)
    paper_id = paper.create_run(snapshot_id, "human:repro-check")
    paper.advance(paper_id, 2_000, "human:repro-check")
    views = PaperViews(paper)
    check = views.reconcile(paper_id)
    if not check["ok"]:
        raise SystemExit(f"paper run does not reconcile: {check}")
    return {
        "snapshot": snapshot_id,
        "replay": run["result_hash"],
        "paper run": paper_id,
        "paper": views.fingerprint(paper_id),
    }


def main() -> None:
    with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
        a, b = fingerprint(Path(first)), fingerprint(Path(second))
    for name in a:
        print(f"{name:<10}{a[name]}  {'ok' if a[name] == b[name] else 'MISMATCH ' + b[name]}")
    if a != b:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
