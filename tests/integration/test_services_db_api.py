import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from trader.api.app import create_app
from trader.data.providers import SyntheticProvider
from trader.db.engine import migrate, open_engine
from trader.db.schema import metadata
from trader.errors import IntegrityError
from trader.journal import audit
from trader.signals.baseline import StrategyConfig


@pytest.fixture
def ran(services):
    snapshot_id, _ = services.ingest(SyntheticProvider())
    return services, snapshot_id, services.replay(snapshot_id, StrategyConfig())


def test_migrations_up_down_up_and_match_the_models(tmp_path):
    engine = open_engine(tmp_path / "m.db")
    migrate(engine)
    found = inspect(engine)
    for table in metadata.tables.values():
        assert [c["name"] for c in found.get_columns(table.name)] == [c.name for c in table.columns]
    migrate(engine, "base", down=True)
    assert inspect(engine).get_table_names() == ["alembic_version"]
    migrate(engine)
    with engine.connect() as c:
        assert c.execute(text("PRAGMA foreign_key_check")).all() == []
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1


@pytest.mark.parametrize(
    "table", ["ledger_entries", "audit_events", "runs", "signals", "portfolio_snapshots"]
)
def test_history_is_append_only(ran, table):
    services = ran[0]
    for statement in (f"DELETE FROM {table}", f"UPDATE {table} SET rowid = rowid"):
        with pytest.raises(Exception, match="append-only"), services.engine.begin() as c:
            c.execute(text(statement))


def test_stored_run_reconciles_and_repeats(ran):
    services, snapshot_id, run_id = ran
    again = services.replay(snapshot_id, StrategyConfig())
    assert services.run(run_id)["result_hash"] == services.run(again)["result_hash"]
    with services.engine.connect() as c:
        cash = c.execute(
            text("SELECT SUM(cash_delta_paise) FROM ledger_entries WHERE run_id=:r"), {"r": run_id}
        ).scalar()
        assert cash == services.portfolio(run_id, limit=1)[0]["cash_paise"]
        assert audit.verify_chain(c) >= 3


def test_audit_chain_detects_edits(ran, tmp_path):
    raw = sqlite3.connect(tmp_path / "edgeloop.db")
    raw.execute("DROP TRIGGER audit_events_no_update")
    raw.execute("UPDATE audit_events SET reason='edited' WHERE seq=1")
    raw.commit()
    with pytest.raises(IntegrityError), ran[0].engine.connect() as c:
        audit.verify_chain(c)


def test_tampered_snapshot_is_refused(ran, tmp_path):
    services, snapshot_id, _ = ran
    path = tmp_path / "snapshots" / snapshot_id / "bars.parquet"
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(IntegrityError):
        services.replay(snapshot_id, StrategyConfig())


TOKEN = "t" * 40


def api(services):
    app = create_app(services, TOKEN)
    return TestClient(app, base_url="http://127.0.0.1", headers={"x-edgeloop-token": TOKEN})


def test_api_serves_real_records_and_research_history_is_read_only(ran):
    services, snapshot_id, run_id = ran
    client = api(services)
    assert client.get("/api/v1/health").json()["live_trading"] is False
    [dataset] = client.get("/api/v1/datasets").json()
    assert dataset["id"] == snapshot_id and dataset["kind"] == "SYNTHETIC"
    page = client.get(f"/api/v1/runs/{run_id}/portfolio?limit=5").json()
    assert len(page["items"]) == 5
    older = client.get(f"/api/v1/runs/{run_id}/portfolio?limit=5&cursor={page['next_cursor']}").json()
    assert older["items"][0]["session"] < page["items"][-1]["session"]
    assert client.get(f"/api/v1/runs/{run_id}/signals").json()
    assert client.get("/api/v1/runs/nope").status_code == 404
    assert client.post("/api/v1/runs").status_code == 405
    assert client.get("/api/v1/health", headers={"host": "evil.example"}).status_code == 400
    changing = {
        path for path, operations in client.app.openapi()["paths"].items() if set(operations) - {"get"}
    }
    assert changing and all(path.startswith("/api/v1/paper/") for path in changing)


def test_early_decisions_with_uncomputable_features_are_served(ran):
    services, _, run_id = ran
    with services.engine.connect() as c:
        first = c.execute(
            text("SELECT MIN(decision_session) FROM signals WHERE run_id=:r"), {"r": run_id}
        ).scalar()
    client = api(services)
    response = client.get(f"/api/v1/runs/{run_id}/signals?session={first}")
    assert response.status_code == 200
    assert response.json()[0]["detail"]["mom_126_5"] is None
