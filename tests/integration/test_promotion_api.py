"""Approval Centre (UI-06) read-only promotion endpoints: no mutating route exists, and an
honest, empty history is reported as such -- never a fabricated approval."""

import pytest
from fastapi.testclient import TestClient

from trader.api.app import create_app
from trader.data.providers import SyntheticProvider

TOKEN = "s" * 40
AUTH = {"x-edgeloop-token": TOKEN}


@pytest.fixture
def client(services):
    services.ingest(SyntheticProvider())
    return TestClient(create_app(services, TOKEN), base_url="http://127.0.0.1")


def test_promotion_history_is_empty_before_any_approval(client):
    response = client.get("/api/v1/promotion/history", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == []


def test_promotion_current_is_honest_when_nothing_has_ever_been_approved(client):
    response = client.get("/api/v1/promotion/current", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["config_hash"] is None
    assert body["resolvable"] is False
    assert "no promotion has ever been approved" in body["detail"]


def test_eligibility_check_on_an_unknown_shadow_run_is_not_found(client):
    response = client.get("/api/v1/promotion/shadow/does-not-exist/eligibility", headers=AUTH)
    assert response.status_code == 404


@pytest.mark.parametrize(
    "method",
    ["post", "put", "patch", "delete"],
)
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/promotion/approve",
        "/api/v1/promotion/rollback",
        "/api/v1/promotion/activate",
        "/api/v1/promotion/current",
        "/api/v1/promotion/history",
    ],
)
def test_no_mutating_promotion_route_exists(client, method, path):
    """CLAUDE.md invariant 5 and the API's own module docstring: approval, rollback and
    activation are CLI-only, human-bound acts -- never reachable by any mutating HTTP verb,
    on any promotion path, including the read-only ones."""
    response = getattr(client, method)(path, headers=AUTH)
    assert response.status_code in (404, 405)
