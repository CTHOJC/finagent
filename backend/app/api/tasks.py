"""Task status / events (PRD V1.1 section 11.3).

GET /tasks/{task_id} and GET /tasks/{task_id}/events. Unknown
task -> 404 TASK_NOT_FOUND.

Day 12 SSE: the events endpoint negotiates on ``Accept`` --
``text/event-stream`` (what browser EventSource sends) streams
Server-Sent Events; anything else returns the original JSON
list, unchanged, so existing polling clients keep working.
Both views read the same append-only ``agent_task_event`` log,
so they can never disagree about what happened.

SSE contract:
- ``id:`` is the event row id; a reconnecting client sends it
  back as ``Last-Event-ID`` and the stream resumes after it
  (no replay, no gap).
- ``event:`` is the event type. The nine PRD 11.3 types are
  task_started, plan_created, agent_started, tool_called,
  tool_completed, agent_completed, review_completed,
  report_generated, task_failed; legacy rows (task_created,
  dispatch_failed, status_changed, step_*) are streamed too,
  under their own names.
- ``data:`` is one JSON object: id, task_id, event_type, step,
  message, created_at, plus the task's current status/progress
  at send time.
- A ``: heartbeat`` comment is sent every ``heartbeat_seconds``
  (default 15) so proxies do not kill an idle stream.
- The stream closes after the task reaches a terminal state
  and every event has been flushed; the client must not
  reconnect for a terminal task (the frontend checks status).
"""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, get_db
from app.models import AgentTask, AgentTaskEvent, AnalysisReport
from app.schemas.task import TaskEventResponse, TaskStatusResponse, TaskStep
from app.services import task_service

router = APIRouter(prefix="/tasks", tags=["tasks"])

_TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}


@router.get("/{task_id}", response_model=TaskStatusResponse)
def get_task_status(
    task_id: str, db: Session = Depends(get_db)
) -> TaskStatusResponse:
    task = task_service.get_task_or_404(db, task_id)
    steps = [
        TaskStep(
            name=str(s.get("name", "")),
            status=str(s.get("status", "")),
            started_at=s.get("started_at"),
            finished_at=s.get("finished_at"),
        )
        for s in (task.steps or [])
        if isinstance(s, dict)
    ]
    # Day 6: link a finished task to its persisted report so the
    # task page can offer "查看研究报告".
    report_row = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.task_id == task_id)
        .first()
    )
    return TaskStatusResponse(
        task_id=task.task_id,
        status=task.status,
        progress=task.progress or 0,
        current_step=task.current_step,
        steps=steps,
        report_id=report_row.report_id if report_row else None,
        total_tokens=task.total_tokens,
        cost_usd=task.cost_usd,
        cost_basis=task.cost_basis,
    )


def _event_payload(event: AgentTaskEvent, task: AgentTask) -> dict:
    return {
        "id": event.id,
        "task_id": event.task_id,
        "event_type": event.event_type,
        "step": event.step,
        "message": event.message,
        "created_at": event.created_at.isoformat()
        if event.created_at else "",
        "status": task.status,
        "progress": task.progress or 0,
        "current_step": task.current_step,
    }


def _format_sse(event: AgentTaskEvent, task: AgentTask) -> str:
    data = json.dumps(_event_payload(event, task), ensure_ascii=False)
    return f"id: {event.id}\nevent: {event.event_type}\ndata: {data}\n\n"


async def _event_stream(
    task_id: str,
    *,
    last_event_id: int,
    poll_seconds: float = 0.5,
    heartbeat_seconds: float = 15.0,
):
    """Yield SSE frames until the task is terminal and flushed.

    Polls the event log internally (the worker may be another
    process; the DB is the shared truth). Each poll uses a
    fresh session so newly committed events are visible.
    """
    cursor = last_event_id
    idle = 0.0
    while True:
        db = SessionLocal()
        try:
            task = (
                db.query(AgentTask)
                .filter(AgentTask.task_id == task_id)
                .first()
            )
            if task is None:
                return
            events = (
                db.query(AgentTaskEvent)
                .filter(
                    AgentTaskEvent.task_id == task_id,
                    AgentTaskEvent.id > cursor,
                )
                .order_by(AgentTaskEvent.id)
                .all()
            )
            frames = []
            for event in events:
                frames.append(_format_sse(event, task))
                cursor = event.id
            terminal = task.status in _TERMINAL
        finally:
            db.close()
        for frame in frames:
            yield frame
        if frames:
            idle = 0.0
        if terminal and not frames:
            return
        await asyncio.sleep(poll_seconds)
        idle += poll_seconds
        if idle >= heartbeat_seconds:
            idle = 0.0
            yield ": heartbeat\n\n"


@router.get("/{task_id}/events")
async def get_task_events(
    task_id: str,
    request: Request,
    db: Session = Depends(get_db),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    # 404 before streaming: an unknown task is a JSON error,
    # never an empty stream.
    task_service.get_task_or_404(db, task_id)
    accept = request.headers.get("accept", "")
    if "text/event-stream" not in accept:
        events = task_service.list_events(db, task_id)
        return [
            TaskEventResponse(
                id=e.id,
                event_type=e.event_type,
                step=e.step,
                message=e.message,
                created_at=e.created_at.isoformat() if e.created_at else "",
            )
            for e in events
        ]
    try:
        cursor = int(last_event_id) if last_event_id else 0
    except ValueError:
        cursor = 0
    return StreamingResponse(
        _event_stream(task_id, last_event_id=cursor),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # Disable proxy buffering (nginx) so frames flush.
            "X-Accel-Buffering": "no",
        },
    )
