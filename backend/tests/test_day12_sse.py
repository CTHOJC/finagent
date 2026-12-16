"""Day 12 SSE tests (PRD V1.1 section 11.3).

Proven here: the graph emits the PRD progress events through
the sink while returning the same final state as invoke; the
worker persists task_started ... report_generated into the
event log; GET /tasks/{id}/events still returns JSON by
default and streams SSE (id/event/data frames, Last-Event-ID
resume, heartbeat, close on terminal) when asked. A real
browser EventSource against a running server is frontend
territory -- verified by build + the stream contract here,
not by a live browser in this suite.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.graph import run_single_stock
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.models import AgentTask, Base
from app.services import task_service
from app.worker.tasks import run_analysis

ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    bind=ENGINE, autoflush=False, autocommit=False
)

PRD_EVENT_TYPES = {
    "task_started", "plan_created", "agent_started", "tool_called",
    "tool_completed", "agent_completed", "review_completed",
    "report_generated", "task_failed",
}


@pytest.fixture(autouse=True)
def _db(monkeypatch):
    Base.metadata.drop_all(ENGINE)
    Base.metadata.create_all(ENGINE)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr("app.worker.tasks.SessionLocal", TestingSessionLocal)
    monkeypatch.setattr("app.api.tasks.SessionLocal", TestingSessionLocal)
    yield
    app.dependency_overrides.pop(get_db, None)
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides.pop(get_db, None)


client = TestClient(app)


def _create_and_run(modules=None) -> str:
    resp = client.post(
        "/api/v1/analysis/tasks",
        json={
            "symbol": "600519.SH",
            "task_type": "comprehensive",
            "modules": modules or ["market", "financial", "news", "rag"],
        },
        headers={"Idempotency-Key": f"sse-{id(object())}"},
    )
    assert resp.status_code == 201, resp.text
    task_id = resp.json()["task_id"]
    result = run_analysis.run(
        task_id, "600519.SH", "comprehensive",
        modules or ["market", "financial", "news", "rag"],
    )
    assert result["status"] == "SUCCEEDED", result
    return task_id


def test_graph_sink_emits_prd_events_and_same_state():
    events: list[tuple] = []
    state = run_single_stock(
        "task-sse-1", "600519.SH",
        modules=["market", "financial", "news", "rag"],
        gateway=Gateway(providers=[MockProvider()]),
        event_sink=lambda t, s, m: events.append((t, s, m)),
    )
    types = [t for t, _, _ in events]
    for expected in (
        "plan_created", "agent_started", "tool_called",
        "tool_completed", "agent_completed", "review_completed",
    ):
        assert expected in types, types
    # Per-agent order: started before completed.
    for agent in ("market", "financial", "news", "rag"):
        started = next(
            i for i, (t, s, _) in enumerate(events)
            if t == "agent_started" and s == agent
        )
        completed = next(
            i for i, (t, s, _) in enumerate(events)
            if t == "agent_completed" and s == agent
        )
        assert started < completed
    # Same final state shape as the invoke path.
    assert state["report"] is not None
    assert state["merge_result"]["statuses"]["rag"] == "unavailable"


def test_worker_event_log_has_prd_lifecycle():
    task_id = _create_and_run()
    events = client.get(f"/api/v1/tasks/{task_id}/events").json()
    types = [e["event_type"] for e in events]
    for expected in (
        "task_started", "plan_created", "agent_started",
        "tool_called", "tool_completed", "agent_completed",
        "review_completed", "report_generated",
    ):
        assert expected in types, types
    assert all(e["id"] is not None for e in events)
    ids = [e["id"] for e in events]
    assert ids == sorted(ids)


def test_sse_stream_frames_and_resume():
    task_id = _create_and_run()
    with client.stream(
        "GET", f"/api/v1/tasks/{task_id}/events",
        headers={"Accept": "text/event-stream"},
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith(
            "text/event-stream"
        )
        body = "".join(resp.iter_text())
    frames = [f for f in body.split("\n\n") if f.strip()]
    assert frames, body
    parsed = []
    for frame in frames:
        lines = dict(
            line.split(": ", 1) for line in frame.splitlines()
            if ": " in line
        )
        parsed.append(lines)
    assert all("id" in f and "event" in f and "data" in f
               for f in parsed)
    payloads = [json.loads(f["data"]) for f in parsed]
    assert payloads[-1]["status"] == "SUCCEEDED"
    assert {f["event"] for f in parsed} & PRD_EVENT_TYPES

    # Resume after the first event: no replay of id <= cursor.
    first_id = int(parsed[0]["id"])
    with client.stream(
        "GET", f"/api/v1/tasks/{task_id}/events",
        headers={
            "Accept": "text/event-stream",
            "Last-Event-ID": str(first_id),
        },
    ) as resp:
        body = "".join(resp.iter_text())
    resumed_ids = [
        int(line.split(": ", 1)[1])
        for line in body.splitlines() if line.startswith("id: ")
    ]
    assert resumed_ids and all(i > first_id for i in resumed_ids)


def test_sse_unknown_task_is_404_json():
    resp = client.get(
        "/api/v1/tasks/does-not-exist/events",
        headers={"Accept": "text/event-stream"},
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == "TASK_NOT_FOUND"


def test_event_stream_heartbeat_on_idle_task():
    db = TestingSessionLocal()
    task = AgentTask(
        task_id="task-sse-idle", symbol="600519.SH",
        task_type="comprehensive", modules=["market"],
        status="PENDING", progress=0, steps=[],
    )
    db.add(task)
    db.commit()
    task_service.add_event(db, task.task_id, "task_created",
                           message="created")
    db.close()

    from app.api.tasks import _event_stream

    async def collect():
        frames = []
        stream = _event_stream(
            "task-sse-idle", last_event_id=0,
            poll_seconds=0.01, heartbeat_seconds=0.03,
        )
        try:
            async for frame in stream:
                frames.append(frame)
                if any("heartbeat" in f for f in frames):
                    break
        finally:
            await stream.aclose()
        return frames

    frames = asyncio.run(asyncio.wait_for(collect(), timeout=5))
    assert any("task_created" in f for f in frames)
    assert any(f.startswith(": heartbeat") for f in frames)
