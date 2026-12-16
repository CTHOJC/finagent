"""Day 8: /health dependency checks are live, not hardcoded "unknown".

Run from backend/: pytest -q
Requires installed dependencies (see requirements.txt).

The /health test pins the MCP aggregate to its deterministic case:
no Provider A URL is configured in this environment (backend/.env
leaves it empty), so the chain is B-stub -> Mock and mcp_provider
must be "degraded" -- Mock alone is never "ok". The other three
dependencies depend on local services, so they are covered by
deterministic unit tests against closed ports / in-memory SQLite
instead of by exact /health values.
"""

import pytest
from fastapi.testclient import TestClient

from app.core import health as health_mod
from app.core.config import get_settings
from app.main import app
from app.services.market import get_gateway

client = TestClient(app)


@pytest.fixture(autouse=True)
def _no_provider_a(monkeypatch):
    # Deterministic MCP aggregate: no Provider A URL -> Mock-only chain.
    monkeypatch.setenv("MCP_PROVIDER_A_URL", "")
    get_settings.cache_clear()
    get_gateway.cache_clear()
    yield
    get_settings.cache_clear()
    get_gateway.cache_clear()


def test_health_mcp_provider_degraded_without_live_provider():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["dependencies"]["mcp_provider"] == "degraded"


def test_check_database_sqlite_ok():
    assert health_mod.check_database("sqlite://") == "ok"


def test_check_database_unreachable_mysql_down():
    # Port 1 on loopback refuses immediately; the 1 s connect
    # timeout only bounds the blackhole case.
    assert (
        health_mod.check_database(
            "mysql+pymysql://finagent:bad@127.0.0.1:1/finagent",
            timeout_seconds=1.0,
        )
        == "down"
    )


def test_check_redis_closed_port_down():
    assert (
        health_mod.check_redis("redis://127.0.0.1:6390/0", timeout_seconds=1.0)
        == "down"
    )


def test_check_celery_worker_unknown_without_broker():
    # Broker on a closed port: worker status cannot be determined,
    # and the check must not hang in kombu retries.
    assert (
        health_mod.check_celery_worker(
            broker_url="redis://127.0.0.1:6390/0", timeout_seconds=1.0
        )
        == "unknown"
    )


def test_check_celery_worker_unknown_for_non_redis_broker():
    assert (
        health_mod.check_celery_worker(broker_url="amqp://guest@localhost//")
        == "unknown"
    )


def test_check_mcp_provider_degraded_without_live_provider():
    assert health_mod.check_mcp_provider() == "degraded"
