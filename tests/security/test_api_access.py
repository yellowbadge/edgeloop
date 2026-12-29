"""Local API protection: token, origin, host, strict bodies, and no way around the risk gate."""

import pytest
from fastapi.testclient import TestClient

from trader.api.app import create_app
from trader.data.providers import SyntheticProvider

TOKEN = "s" * 40
AUTH = {"x-edgeloop-token": TOKEN}


@pytest.fixture
def client(services):
    snapshot_id, _ = services.ingest(SyntheticProvider())
    client = TestClient(create_app(services, TOKEN), base_url="http://127.0.0.1")
    client.snapshot_id = snapshot_id
    return client


@pytest.mark.parametrize("headers", [{}, {"x-edgeloop-token": "wrong"}, {"x-edgeloop-token": TOKEN[:-1]}])
def test_reads_and_changes_need_the_session_token(client, headers):
    assert client.get("/api/v1/datasets", headers=headers).status_code == 401
    assert client.get("/api/v1/paper/status", headers=headers).status_code == 401
    halt = client.post("/api/v1/paper/risk/halt", json={"reason": "nope"}, headers=headers)
    assert halt.status_code == 401
    assert client.get("/api/v1/paper/status", headers=AUTH).json()["risk_state"] == "RUNNING"


@pytest.mark.parametrize(
    "extra",
    [{"origin": "http://evil.example"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}],
)
def test_cross_origin_changes_are_refused(client, extra):
    response = client.post("/api/v1/paper/risk/halt", json={"reason": "csrf"}, headers=AUTH | extra)
    assert response.status_code == 403
    assert client.get("/api/v1/paper/status", headers=AUTH).json()["risk_state"] == "RUNNING"


def test_foreign_host_is_rejected(client):
    assert client.get("/api/v1/health", headers={"host": "evil.example"}).status_code == 400


@pytest.mark.parametrize(
    ("path", "body", "status"),
    [
        ("/api/v1/paper/risk/halt", {}, 422),
        ("/api/v1/paper/risk/halt", {"reason": ""}, 422),
        ("/api/v1/paper/risk/disable", {"reason": "please"}, 422),
        ("/api/v1/paper/risk/reset", {"reason": "not halted"}, 409),
        ("/api/v1/paper/runs", {"dataset_id": "x", "policy": {"max_position_pct": 100}}, 422),
        ("/api/v1/paper/runs", {"dataset_id": "missing"}, 404),
        ("/api/v1/paper/runs/abc/advance", {"sessions": 10_000}, 422),
        ("/api/v1/paper/orders/nope/confirm", None, 404),
        ("/api/v1/paper/risk-policy", {"max_position_pct": 100}, (404, 405)),
        ("/api/v1/paper/runs/abc/strategy", {"strategy": {}, "reason": "ab"}, 422),
        ("/api/v1/paper/runs/abc/strategy", {"strategy": {}, "reason": "try it"}, 404),
        ("/api/v1/paper/runs/abc/strategy/rollback", {"reason": "ab"}, 422),
        ("/api/v1/paper/runs/abc/strategy/rollback", {"reason": "try it"}, 404),
    ],
)
def test_invalid_changes_are_rejected(client, path, body, status):
    response = client.post(path, json=body, headers=AUTH)
    assert response.status_code in (status if isinstance(status, tuple) else (status,))


@pytest.mark.parametrize("sessions", ["3", True, 2.0])
def test_request_types_are_strict(client, sessions):
    response = client.post("/api/v1/paper/runs/abc/advance", json={"sessions": sessions}, headers=AUTH)
    assert response.status_code == 422


def test_the_schema_is_not_served_without_a_session(client):
    assert client.get("/openapi.json").status_code == 404


def test_form_posts_cannot_change_anything(client):
    response = client.post("/api/v1/paper/risk/halt", data={"reason": "form post"}, headers=AUTH)
    assert response.status_code == 422


def test_api_drives_the_same_gated_engine_as_the_cli(client, services):
    from trader.orchestration.paper import PaperService
    from trader.orchestration.paper_views import PaperViews

    run = client.post("/api/v1/paper/runs", json={"dataset_id": client.snapshot_id}, headers=AUTH).json()
    assert run["mode"] == "PAPER" and run["data_kind"] == "SYNTHETIC"
    base = f"/api/v1/paper/runs/{run['id']}"
    after = client.post(f"{base}/advance", json={"sessions": 40}, headers=AUTH).json()
    assert after["steps"] == 40 and after["latest_job"]["status"] == "completed"
    scout = client.get(f"{base}/scout", headers=AUTH).json()
    book = client.get(f"{base}/portfolio", headers=AUTH).json()
    journal = client.get(f"{base}/journal?q=buy&limit=5", headers=AUTH).json()
    assert scout["items"] and book["positions"] and journal["total"] >= len(journal["items"]) > 0
    trace = client.get(f"/api/v1/paper/decisions/{journal['items'][0]['decision_id']}", headers=AUTH)
    assert trace.status_code == 200
    assert client.get(f"{base}/reconcile", headers=AUTH).json()["ok"]
    # The CLI's service sees exactly the same state, and a halt made here binds it.
    assert PaperViews(PaperService(services)).run(run["id"])["nav_paise"] == after["nav_paise"]
    client.post("/api/v1/paper/risk/halt", json={"reason": "stop"}, headers=AUTH)
    PaperService(services).advance(run["id"], 20, "human:local-cli")
    latest = client.get(f"{base}/scout", headers=AUTH).json()["items"]
    assert all(i["approved"] == 0 for i in latest if i["action"] == "BUY")


def test_strategy_change_and_rollback_via_api(client):
    """EL-024: strategy change and rollback are reachable over HTTP, not only as a bare service call."""
    run = client.post("/api/v1/paper/runs", json={"dataset_id": client.snapshot_id}, headers=AUTH).json()
    base = f"/api/v1/paper/runs/{run['id']}"
    changed = client.post(
        f"{base}/strategy",
        json={"strategy": {"id": "tighter", "max_names": 5}, "reason": "try fewer names"},
        headers=AUTH,
    )
    assert changed.status_code == 200 and changed.json()["strategy_id"] == "tighter"
    rolled = client.post(f"{base}/strategy/rollback", json={"reason": "undo"}, headers=AUTH)
    assert rolled.status_code == 200 and rolled.json()["strategy_id"] == run["strategy_id"]


def test_research_models_route_requires_no_side_effect_and_starts_empty(client):
    """M3 acceptance: the diagnostics view is a pure read -- GET never fits or registers anything,
    unlike every state-changing route above, which needs the Origin check this route skips."""
    assert client.get("/api/v1/research/models", headers=AUTH).json() == []
    assert client.get("/api/v1/research/models", headers=AUTH).json() == []  # calling it again is a no-op


def test_research_models_route_requires_the_session_token(client):
    assert client.get("/api/v1/research/models").status_code == 401


def test_research_learning_loop_routes_require_no_side_effect_and_start_empty(client):
    """M4 acceptance: findings, generations and experiments are all pure reads -- GET fits no
    model, reviews no run, registers no trial, and calling any of them twice is a no-op."""
    for path in ("/api/v1/research/findings", "/api/v1/research/generations", "/api/v1/research/experiments"):
        assert client.get(path, headers=AUTH).json() == []
        assert client.get(path, headers=AUTH).json() == []


def test_research_learning_loop_routes_require_the_session_token(client):
    for path in ("/api/v1/research/findings", "/api/v1/research/generations", "/api/v1/research/experiments"):
        assert client.get(path).status_code == 401
