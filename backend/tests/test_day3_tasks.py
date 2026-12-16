"""Day 3 tests: market service via Gateway, task creation /
idempotency / status / events, state machine, Celery worker step,
timeout recovery (PRD V1.1 sections 6.2, 11.3, 12).

No live network, no MySQL, no Redis: the Gateway falls back to
the Mock provider (labelled mock, price None) and the task DB is
SQLite in-memory via a ``get_db`` override. What these tests prove
is the contract -- status flow, idempotency, and the worker step --
not that a real Celery worker with Redis is running; that needs
Docker verification (Day 9). Dispatch against the dead local
broker must fail fast with a ``dispatch_failed`` event, never hang
the request (kombu retries take ~19s if called directly).
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import get_db
from app.main import app
from app.models import AgentTask, Base
from app.schemas.task import CreateTaskRequest
from app.services import task_service
from app.worker.tasks import run_analysis

ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(bind=ENGINE, autoflush=False, autocommit=False)


def _override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(autouse=True)
def _db(monkeypatch):
    Base.metadata.drop_all(ENGINE)
    Base.metadata.create_all(ENGINE)
    # Dependency overrides are per-application: the routes live on
    # the mounted /api/v1 sub-app, so the override must be set
    # there too -- setting it only on the main app silently leaves
    # the real MySQL get_db in place (connection refused locally).
    app.dependency_overrides[get_db] = _override_get_db
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides[get_db] = _override_get_db
    # The Celery worker opens its own session; point it at SQLite.
    monkeypatch.setattr("app.worker.tasks.SessionLocal", TestingSessionLocal)
    yield
    app.dependency_overrides.pop(get_db, None)
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides.pop(get_db, None)


client = TestClient(app)


def _create(symbol="600519.SH", key=None):
    headers = {}
    if key:
        headers["Idempotency-Key"] = key
    return client.post(
        "/api/v1/analysis/tasks",
        json={"symbol": symbol, "task_type": "comprehensive",
              "modules": ["market", "financial", "news"]},
        headers=headers,
    )


def test_search_600519_returns_mock_item_labelled():
    resp = client.get("/api/v1/stocks/search", params={"q": "600519"})
    assert resp.status_code == 200
    assert resp.json() == {
        "items": [
            {"symbol": "600519.SH", "name": "贵州茅台（模拟数据）", "exchange": "SSE"}
        ]
    }


def test_search_no_match_returns_empty_not_error():
    resp = client.get("/api/v1/stocks/search", params={"q": "不存在的股票"})
    assert resp.status_code == 200
    assert resp.json() == {"items": []}


def test_quote_mock_has_no_real_price():
    resp = client.get("/api/v1/stocks/600519.SH/quote")
    assert resp.status_code == 200
    body = resp.json()
    assert body["quote"]["price"] is None
    assert body["metadata"]["data_mode"] == "mock"
    assert body["metadata"]["source"] == "mock"


def test_create_task_pending_and_dispatch_failed_recorded():
    resp = _create(key="key-day3-1")
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "PENDING"
    task_id = body["task_id"]

    status = client.get(f"/api/v1/tasks/{task_id}")
    assert status.status_code == 200
    assert status.json()["status"] == "PENDING"
    assert status.json()["progress"] == 0
    # Day 12: the rag step joined the stage list.
    assert [s["name"] for s in status.json()["steps"]] == [
        "plan", "market", "financial", "news", "rag", "review", "report",
    ]

    events = client.get(f"/api/v1/tasks/{task_id}/events")
    types = [e["event_type"] for e in events.json()]
    assert "task_created" in types
    # No Redis locally: dispatch fails fast and is recorded, the
    # task stays PENDING instead of the request hanging (~19s).
    assert "dispatch_failed" in types


def test_idempotency_same_key_returns_same_task():
    first = _create(key="key-day3-2")
    second = _create(key="key-day3-2")
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["task_id"] == second.json()["task_id"]


def test_idempotency_same_key_different_payload_is_409():
    _create(symbol="600519.SH", key="key-day3-3")
    resp = _create(symbol="000001.SZ", key="key-day3-3")
    assert resp.status_code == 409
    assert resp.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


def test_get_unknown_task_is_404():
    resp = client.get("/api/v1/tasks/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["code"] == "TASK_NOT_FOUND"


def test_worker_run_completes_task_with_report():
    task_id = _create(key="key-day3-4").json()["task_id"]
    result = run_analysis.run(task_id, "600519.SH", "comprehensive",
                              ["market", "financial", "news"])
    # Day 6: the worker runs the full graph (review + report)
    # and the task ends SUCCEEDED at 100%, not RUNNING at 65%.
    assert result["status"] == "SUCCEEDED"
    assert result["progress"] == 100

    status = client.get(f"/api/v1/tasks/{task_id}").json()
    assert status["status"] == "SUCCEEDED"
    assert status["current_step"] == "report"
    steps = {s["name"]: s["status"] for s in status["steps"]}
    assert steps["plan"] == "completed"
    assert steps["market"] == "completed"
    # Day 5: financial / news ran and were marked unavailable
    # (Mock has no fixture), so the steps are skipped, not pending.
    assert steps["financial"] == "skipped"
    assert steps["news"] == "skipped"
    assert steps["review"] == "completed"
    assert steps["report"] == "completed"

    events = client.get(f"/api/v1/tasks/{task_id}/events").json()
    assert any(e["event_type"] == "report_generated" for e in events)


def test_worker_run_is_idempotent_on_redelivery():
    task_id = _create(key="key-day3-5").json()["task_id"]
    run_analysis.run(task_id, "600519.SH", "comprehensive", ["market"])
    again = run_analysis.run(task_id, "600519.SH", "comprehensive", ["market"])
    assert again["status"] == "SUCCEEDED"  # not re-run, not an error


def test_illegal_transition_is_rejected():
    db = TestingSessionLocal()
    task = task_service.create_task(
        db,
        CreateTaskRequest(symbol="600519.SH"),
        dispatch=lambda *a: None,
    )
    with pytest.raises(ValueError, match="illegal task transition"):
        task_service.transition(db, task, "SUCCEEDED")
    db.close()


def test_stale_running_task_is_recovered_to_failed():
    db = TestingSessionLocal()
    task = task_service.create_task(
        db,
        CreateTaskRequest(symbol="600519.SH"),
        dispatch=lambda *a: None,
    )
    task_service.transition(db, task, "RUNNING")
    # Pretend the worker died 20 minutes ago.
    task.updated_at = datetime.now(timezone.utc) - timedelta(minutes=20)
    db.commit()
    recovered = task_service.recover_stale_tasks(db, timeout_seconds=600)
    assert [t.task_id for t in recovered] == [task.task_id]
    assert task.status == "FAILED"
    assert "timeout_recovered" in (task.error_message or "")
    db.close()


def test_pending_task_is_not_reclaimed_by_sweep():
    db = TestingSessionLocal()
    task = task_service.create_task(
        db,
        CreateTaskRequest(symbol="600519.SH"),
        dispatch=lambda *a: None,
    )
    task.updated_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    assert task_service.recover_stale_tasks(db, timeout_seconds=600) == []
    assert task.status == "PENDING"
    db.close()
