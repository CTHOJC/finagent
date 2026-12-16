"""Analysis task schemas (PRD V1.1 sections 5.3, 11.3).

Task status values: PENDING, RUNNING, SUCCEEDED, FAILED, CANCELLED.
"""

from pydantic import BaseModel, Field


class CreateTaskRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=20, examples=["600519.SH"])
    task_type: str = Field(default="comprehensive")
    modules: list[str] = Field(default_factory=lambda: ["market", "financial", "news", "rag"])


class CreateTaskResponse(BaseModel):
    task_id: str
    status: str = "PENDING"
    created_at: str = Field(description="ISO 8601 with timezone")


class TaskStep(BaseModel):
    name: str
    status: str
    started_at: str | None = None
    finished_at: str | None = None


class TaskStatusResponse(BaseModel):
    task_id: str
    status: str
    progress: int = Field(ge=0, le=100, default=0)
    current_step: str | None = None
    steps: list[TaskStep] = Field(default_factory=list)
    # Day 6: the persisted report for a SUCCEEDED task, if any.
    # None while the task is still running or has no report.
    report_id: str | None = None
    # Day 8: per-task LLM cost (Alembic 006, persisted by the
    # worker). None while the task has not run, or when a used
    # model has no price on file (cost_basis then says why).
    total_tokens: int | None = None
    cost_usd: float | None = None
    cost_basis: str | None = None


class TaskEventResponse(BaseModel):
    """One row of GET /tasks/{task_id}/events (PRD 11.3).

    Day 12: ``id`` is the event-log row id, shared with the SSE
    stream's ``id:`` / ``Last-Event-ID`` resume cursor.
    """

    id: int | None = None
    event_type: str
    step: str | None = None
    message: str | None = None
    created_at: str
