"""Task service: creation, state machine, idempotency, events,
timeout recovery (PRD V1.1 sections 6.2, 11.3, 12).

State machine (enforced here, not in the model):
    PENDING   -> RUNNING | CANCELLED
    RUNNING   -> SUCCEEDED | FAILED | CANCELLED
    SUCCEEDED | FAILED | CANCELLED -> (terminal, no outgoing)

Idempotency: POST /analysis/tasks with an ``Idempotency-Key``
returns the same task for the same key + same payload; the same
key with a different payload is a 409. A task that was created
but never dispatched (broker down -- see worker.dispatch) stays
PENDING with a ``dispatch_failed`` event instead of failing the
request: it is recoverable by re-dispatch, and the timeout sweep
only reclaims RUNNING tasks, never PENDING ones.

Timeout recovery: a task stuck in RUNNING longer than
``timeout_seconds`` (default 600s, matching the Celery hard limit)
is moved to FAILED with ``timeout_recovered`` so no task stays
RUNNING forever.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.exceptions import ApiError
from app.models import AgentTask, AgentTaskEvent
from app.schemas.task import CreateTaskRequest

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": {"RUNNING", "CANCELLED"},
    "RUNNING": {"SUCCEEDED", "FAILED", "CANCELLED"},
    "SUCCEEDED": set(),
    "FAILED": set(),
    "CANCELLED": set(),
}

TERMINAL_STATUSES = {"SUCCEEDED", "FAILED", "CANCELLED"}

# PRD 5.3 stages, in order (Day 12 adds "rag"). The worker runs "plan" +
# "market" / "financial" / "news" through LangGraph + Merge;
# review / report land Day 6, and stay "pending" until then.
STEP_NAMES = ["plan", "market", "financial", "news", "rag", "review", "report"]
STEP_PROGRESS = {
    "plan": 10,
    "market": 30,
    "financial": 50,
    "news": 65,
    "rag": 72,
    "review": 80,
    "report": 95,
}

DEFAULT_TASK_TIMEOUT_SECONDS = 600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _initial_steps() -> list[dict]:
    return [
        {"name": name, "status": "pending", "started_at": None, "finished_at": None}
        for name in STEP_NAMES
    ]


def _add_event(
    db: Session,
    task: AgentTask,
    event_type: str,
    *,
    step: str | None = None,
    message: str | None = None,
) -> AgentTaskEvent:
    event = AgentTaskEvent(
        task_id=task.task_id,
        event_type=event_type,
        step=step,
        message=message,
    )
    db.add(event)
    return event


def _same_payload(task: AgentTask, payload: CreateTaskRequest) -> bool:
    return (
        task.symbol == payload.symbol
        and task.task_type == payload.task_type
        and list(task.modules or []) == list(payload.modules)
    )


def create_task(
    db: Session,
    payload: CreateTaskRequest,
    *,
    idempotency_key: str | None = None,
    dispatch=None,
) -> AgentTask:
    """Create a PENDING task (or return the existing one for a
    repeated idempotency key) and hand it to the Celery worker.

    ``dispatch`` defaults to the real Celery dispatch in
    app.worker.tasks; tests inject a fake. A dispatch failure never
    fails creation -- it is recorded as an event.
    """
    if dispatch is None:
        from app.worker.tasks import dispatch_analysis_task

        dispatch = dispatch_analysis_task
    if idempotency_key:
        existing = (
            db.query(AgentTask)
            .filter(AgentTask.idempotency_key == idempotency_key)
            .first()
        )
        if existing is not None:
            if not _same_payload(existing, payload):
                raise ApiError(
                    "IDEMPOTENCY_KEY_REUSED",
                    "Idempotency-Key was already used with a different payload.",
                    status_code=409,
                )
            return existing
    task = AgentTask(
        task_id=str(uuid.uuid4()),
        symbol=payload.symbol,
        task_type=payload.task_type,
        modules=list(payload.modules),
        status="PENDING",
        progress=0,
        steps=_initial_steps(),
        idempotency_key=idempotency_key,
    )
    db.add(task)
    _add_event(db, task, "task_created", message=f"task created for {payload.symbol}")
    db.commit()
    db.refresh(task)
    try:
        celery_task_id = dispatch(
            task.task_id, task.symbol, task.task_type, list(task.modules or [])
        )
        if celery_task_id:
            task.celery_task_id = celery_task_id
            db.commit()
    except Exception as exc:  # broker down etc.: keep PENDING, record it
        _add_event(
            db,
            task,
            "dispatch_failed",
            message=f"Celery dispatch failed, task stays PENDING: {exc}",
        )
        db.commit()
    return task


def add_event(
    db: Session,
    task_id: str,
    event_type: str,
    *,
    step: str | None = None,
    message: str | None = None,
) -> AgentTaskEvent:
    """Append one event row (Day 12 SSE sink writes through here)."""
    event = AgentTaskEvent(
        task_id=task_id, event_type=event_type, step=step,
        message=message,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def get_task_or_404(db: Session, task_id: str) -> AgentTask:
    task = db.query(AgentTask).filter(AgentTask.task_id == task_id).first()
    if task is None:
        raise ApiError("TASK_NOT_FOUND", f"task not found: {task_id}", status_code=404)
    return task


def list_events(db: Session, task_id: str) -> list[AgentTaskEvent]:
    get_task_or_404(db, task_id)
    return (
        db.query(AgentTaskEvent)
        .filter(AgentTaskEvent.task_id == task_id)
        .order_by(AgentTaskEvent.id)
        .all()
    )


def transition(
    db: Session,
    task: AgentTask,
    new_status: str,
    *,
    progress: int | None = None,
    current_step: str | None = None,
    error: str | None = None,
) -> AgentTask:
    allowed = ALLOWED_TRANSITIONS.get(task.status, set())
    if new_status not in allowed:
        raise ValueError(f"illegal task transition: {task.status} -> {new_status}")
    task.status = new_status
    if progress is not None:
        task.progress = progress
    if current_step is not None:
        task.current_step = current_step
    if error is not None:
        task.error_message = error
    now = _now()
    if new_status == "RUNNING" and task.started_at is None:
        task.started_at = now
    if new_status in TERMINAL_STATUSES:
        task.finished_at = now
        if progress is None:
            task.progress = 100 if new_status == "SUCCEEDED" else task.progress
    task.updated_at = now
    _add_event(db, task, "status_changed", message=f"{task.status}")
    # Day 12 (PRD 11.3 SSE): lifecycle events with their PRD
    # names, in addition to the legacy status_changed row the
    # JSON polling contract already exposes.
    if new_status == "RUNNING":
        _add_event(db, task, "task_started",
                   message=f"task started for {task.symbol}")
    elif new_status == "FAILED":
        _add_event(db, task, "task_failed",
                   message=error or task.error_message or "task failed")
    db.commit()
    db.refresh(task)
    return task


def update_step(
    db: Session,
    task: AgentTask,
    step_name: str,
    status: str,
    *,
    message: str | None = None,
) -> AgentTask:
    """Mark one PRD stage started/completed/failed/skipped."""
    now = _now().isoformat()
    steps = [dict(s) for s in (task.steps or [])]
    for step in steps:
        if step["name"] == step_name:
            step["status"] = status
            if status in ("running", "completed", "failed", "skipped"):
                if step.get("started_at") is None:
                    step["started_at"] = now
                if status in ("completed", "failed", "skipped"):
                    step["finished_at"] = now
            break
    else:
        steps.append(
            {"name": step_name, "status": status, "started_at": now,
             "finished_at": now if status != "running" else None}
        )
    task.steps = steps
    task.current_step = step_name
    task.progress = STEP_PROGRESS.get(step_name, task.progress)
    task.updated_at = _now()
    _add_event(db, task, f"step_{status}", step=step_name, message=message)
    db.commit()
    db.refresh(task)
    return task


def recover_stale_tasks(
    db: Session,
    *,
    timeout_seconds: int = DEFAULT_TASK_TIMEOUT_SECONDS,
    now: datetime | None = None,
) -> list[AgentTask]:
    """Move RUNNING tasks untouched for longer than the timeout to
    FAILED. Returns the recovered tasks. PENDING tasks are never
    reclaimed here -- a PENDING task may simply be waiting for a
    worker that is down, and re-dispatch must stay possible."""
    now = now or _now()
    cutoff = now - timedelta(seconds=timeout_seconds)
    stale = (
        db.query(AgentTask)
        .filter(
            AgentTask.status == "RUNNING",
            AgentTask.updated_at < cutoff,
        )
        .all()
    )
    for task in stale:
        task.status = "FAILED"
        task.error_message = (
            f"timeout_recovered: no update for {timeout_seconds}s "
            "(Celery task_time_limit)"
        )
        task.finished_at = now
        task.updated_at = now
        _add_event(db, task, "task_failed", message=task.error_message)
    if stale:
        db.commit()
    return stale
