"""Smoke tests for /health and stock search.

Run from backend/: pytest -q
Requires installed dependencies (see requirements.txt).
"""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_returns_ok_and_live_dependencies():
    # Day 8: dependencies are live-checked, no longer hardcoded
    # "unknown". Exact values depend on the environment (no MySQL /
    # Redis / worker in the test env), so assert shape + allowed
    # values here; the deterministic cases live in test_day8_health.
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert set(body["dependencies"]) == {
        "mysql",
        "redis",
        "celery_worker",
        "mcp_provider",
    }
    assert all(
        value in ("ok", "degraded", "unknown", "down")
        for value in body["dependencies"].values()
    )


def test_search_no_match_returns_empty_items():
    # Day 3: search is Gateway-backed (A -> B -> Mock). The Mock
    # provider has no fixture for bare "茅台", so this is a genuine
    # no-match -- an empty list, not an upstream failure.
    resp = client.get("/api/v1/stocks/search", params={"q": "茅台"})
    assert resp.status_code == 200
    assert resp.json() == {"items": []}


def test_search_requires_query():
    resp = client.get("/api/v1/stocks/search", params={"q": ""})
    assert resp.status_code == 422
