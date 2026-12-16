"""Analysis task creation (PRD V1.1 section 11.3).

Day 3: creates the ``agent_task`` row (PENDING) and dispatches the
Celery worker. Supports the ``Idempotency-Key`` header: repeating
a key with the same payload returns the same task_id; the same key
with a different payload is a 409. Never uses FastAPI
BackgroundTasks -- execution lives in the independent Celery
worker (app/worker/tasks.py).
"""

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.task import CreateTaskRequest, CreateTaskResponse
from app.services import task_service

router = APIRouter(prefix="/analysis", tags=["analysis"])


@router.post(
    "/tasks",
    response_model=CreateTaskResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_analysis_task(
    request: Request,
    payload: CreateTaskRequest,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> CreateTaskResponse:
    _ = request  # request_id is attached by middleware; kept for logging
    task = task_service.create_task(
        db, payload, idempotency_key=idempotency_key
    )
    created_at = task.created_at.isoformat() if task.created_at else ""
    return CreateTaskResponse(
        task_id=task.task_id, status=task.status, created_at=created_at
    )
