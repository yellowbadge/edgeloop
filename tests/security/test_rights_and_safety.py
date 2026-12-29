import json
import re
from datetime import date
from pathlib import Path

import pytest

from trader.config import assert_safe_data_dir
from trader.data.providers import FileProvider
from trader.data.rights import SYNTHETIC, Purpose, Rights, combine
from trader.data.synthetic import generate
from trader.errors import RightsDenied, UnsafeLocation, ValidationFailed
from trader.execution import costs
from trader.signals.baseline import StrategyConfig

ROOT = Path(__file__).resolve().parents[2]


def write_import(directory: Path, **overrides) -> Path:
    data = generate(3, n_instruments=12, n_sessions=420)
    manifest = {
        "source": "hand-made test files",
        "license_ref": "own test data",
        "rights_holder": "tester",
        "permitted_purposes": ["ingest", "persist", "research", "simulate"],
        "acquisition_date": "2026-01-01",
        "coverage": "12 made-up names",
        "attestation": True,
        **overrides,
    }
    (directory / "rights.json").write_text(json.dumps(manifest))

    def write(name, columns, rows):
        lines = [",".join(columns)] + [",".join("" if v is None else str(v) for v in r) for r in rows]
        (directory / f"{name}.csv").write_text("\n".join(lines) + "\n")

    write("calendar", ["session"], [[s] for s in data.sessions])
    write(
        "instruments",
        ["id", "symbol", "sector", "active_from", "active_to"],
        [[i.id, i.symbol, i.sector, i.active_from, i.active_to] for i in data.instruments],
    )
    write(
        "bars",
        ["instrument_id", "session", "available_at", "open", "high", "low", "close", "volume"],
        [
            [
                b.instrument_id,
                b.session,
                b.available_at.isoformat(),
                None if b.open is None else b.open / 100,
                b.high / 100,
                b.low / 100,
                b.close / 100,
                b.volume,
            ]
            for b in data.bars
        ],
    )
    write(
        "membership",
        ["instrument_id", "change", "effective_date", "available_at"],
        [[m.instrument_id, m.change, m.effective_date, m.available_at.isoformat()] for m in data.membership],
    )
    return directory


def test_imported_data_cannot_be_simulated_while_fees_are_unverified(tmp_path, services):
    snapshot_id, _ = services.ingest(FileProvider(write_import(tmp_path)))
    with pytest.raises(ValidationFailed, match="FEE_ACCURACY_UNVERIFIED"):
        services.replay(snapshot_id, StrategyConfig())


def test_import_keeps_only_declared_and_permitted_purposes(tmp_path, services, monkeypatch):
    # Pretend fees are verified so the export-rights rule can be exercised on imported data.
    monkeypatch.setattr(costs, "FEE_ACCURACY", "verified")
    snapshot_id, _ = services.ingest(
        FileProvider(
            write_import(
                tmp_path,
                permitted_purposes=[
                    "ingest",
                    "persist",
                    "research",
                    "simulate",
                    "publish",
                    "third_party_process",
                ],
            )
        )
    )
    allowed = services.dataset(snapshot_id)["allowed_purposes"]
    assert "publish" not in allowed and "third_party_process" not in allowed
    run_id = services.replay(snapshot_id, StrategyConfig())
    with pytest.raises(RightsDenied):  # export_local was never granted
        services.export_run(run_id, tmp_path / "out.json")
    assert not (tmp_path / "out.json").exists()


def test_research_without_simulate_right_is_blocked(tmp_path, services):
    snapshot_id, _ = services.ingest(
        FileProvider(write_import(tmp_path, permitted_purposes=["ingest", "persist", "research"]))
    )
    with pytest.raises(RightsDenied):
        services.replay(snapshot_id, StrategyConfig())


@pytest.mark.parametrize(
    "overrides",
    [
        {"attestation": False},
        {"expires_on": "2020-01-01"},
        {"permitted_purposes": ["research"]},
        {"source": "https://www.nseindia.com/market-data"},
    ],
)
def test_unauthorised_imports_store_nothing(tmp_path, services, overrides):
    with pytest.raises(RightsDenied):
        services.ingest(FileProvider(write_import(tmp_path, **overrides)))
    assert services.datasets() == [] and not (services.data_dir / "snapshots").exists()


def test_missing_manifest_is_denied_and_bad_rows_are_reported(tmp_path, services):
    write_import(tmp_path)
    (tmp_path / "bars.csv").write_text(
        "instrument_id,session,high,low,close,volume,available_at\n"
        "SYN01,2024-10-01,1,1,1.001,1,2024-10-01T10:30:00+00:00\n"
    )
    with pytest.raises(ValidationFailed, match="bars row 2"):
        services.ingest(FileProvider(tmp_path))
    (tmp_path / "rights.json").unlink()
    with pytest.raises(RightsDenied):
        services.ingest(FileProvider(tmp_path))


def test_policy_rules():
    today = date(2026, 12, 23)
    stale = Rights("p", "p", frozenset(Purpose), date(2026, 1, 1))
    with pytest.raises(RightsDenied):
        stale.require(Purpose.INGEST, today)
    with pytest.raises(RightsDenied):
        Rights("u", "u", frozenset(Purpose), None, reviewed=False).require(Purpose.RESEARCH, today)
    narrow = Rights("n", "n", frozenset({Purpose.RESEARCH}), None)
    assert combine([SYNTHETIC, narrow]).allowed == {Purpose.RESEARCH}
    with pytest.raises(RightsDenied):
        combine([])


def test_data_directory_must_be_local_and_outside_git(tmp_path):
    for bad in ("Desktop/x", "Documents/x", "Library/Mobile Documents/x"):
        with pytest.raises(UnsafeLocation):
            assert_safe_data_dir(tmp_path / bad, home=tmp_path)
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(UnsafeLocation):
        assert_safe_data_dir(tmp_path / "repo" / "data", home=tmp_path)


def test_no_broker_network_or_secret_code_in_the_package():
    source = "\n".join(p.read_text() for p in (ROOT / "src").rglob("*.py"))
    banned = (
        r"^\s*(import|from)\s+(requests|httpx|urllib|aiohttp|kiteconnect|upstox\w*|smartapi|anthropic)\b",
        r"place_order|/order/place|access_token|api_secret|client_secret",
    )
    for pattern in banned:
        assert not re.search(pattern, source, re.MULTILINE | re.IGNORECASE), pattern
