"""SQLAlchemy models (PRD V1.1 sections 6.1, 11.2).

Day 3: ``agent_task`` + ``agent_task_event`` only. Other tables
(stock_basic, analysis_report, tool_call_log, agent_execution,
admin_user) land with the features that write them; every table is
created via an Alembic migration, never by hand.

Task status values (PRD 5.3): PENDING, RUNNING, SUCCEEDED, FAILED,
CANCELLED. The allowed transitions live in app/services/task_service
-- the model stores state, the service enforces the machine.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


class AgentTask(Base):
    __tablename__ = "agent_task"

    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    task_type: Mapped[str] = mapped_column(String(32), default="comprehensive")
    modules: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    current_step: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # PRD 5.3 / 11.3 steps: plan, market, financial, news, review,
    # report -- each {"name", "status", "started_at", "finished_at"}.
    steps: Mapped[list] = mapped_column(JSON, default=list)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(64), nullable=True, unique=True
    )
    celery_task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Day 4: LangGraph Market Agent structured output, persisted by
    # the worker so a market result survives the process (PRD 8.3 /
    # Day 4 acceptance "Market 结果可持久化"). JSON, nullable until
    # the market step runs; Mock results keep price None inside it.
    market_result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Day 5: LangGraph Financial / News Agent structured outputs,
    # persisted by the worker (PRD 8.3 / Day 5 acceptance "并行三路
    # 可运行，不可用时明确标记 unavailable"). Nullable until those
    # steps run; an unavailable result is still a dict (status
    # "unavailable"), never a silent NULL.
    financial_result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    news_result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Day 12: RAG Agent structured output (cited chunks), persisted
    # like the other agent results (Alembic 007). Nullable until
    # the rag module runs; "unavailable" (no documents / no hits)
    # is still a dict, never a silent NULL.
    rag_result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Day 7: per-task LLM cost, persisted by the worker from the
    # graph state's finalized token_usage / cost_usd (PRD 8.3 /
    # Day 7 acceptance "单任务成本可量"). Token counts are the
    # measured usage summed over every LLM call in the run;
    # cost_usd is None when a used model has no price on file
    # (see app/agents/pricing.py) -- never an invented number.
    # llm_models_json maps model name to its summed tokens.
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_basis: Mapped[str | None] = mapped_column(String(256), nullable=True)
    llm_models_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AgentTaskEvent(Base):
    """Append-only event log for one task -- what GET
    /tasks/{task_id}/events polls (PRD 11.3, polling by default)."""

    __tablename__ = "agent_task_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_task.task_id"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    step: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now
    )


class AnalysisReport(Base):
    """Persisted ten-section report (PRD V1.1 sections 9.2, 11.2).

    Day 6: one report per task (``task_id`` unique -- a worker
    re-delivery must not create a second report for the same
    task). ``content_json`` holds the full report dict as the
    graph assembled it (sections / evidence / warnings /
    disclaimer); ``title`` / ``summary`` are columns for
    listing, ``review_json`` keeps the deterministic + LLM
    review that produced it.
    """

    __tablename__ = "analysis_report"

    report_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_task.task_id"), nullable=False, unique=True
    )
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    warnings_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    review_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now
    )


class RagDocument(Base):
    """One uploaded announcement / financial-report document
    (Day 12, RAG restricted edition, Alembic 007).

    The row is the management record; chunk vectors live in
    Qdrant and the original file in local/MinIO storage under
    ``storage_key``. ``source_label`` is the honesty contract:
    ``user_upload`` (user-supplied, traceable but not
    authority-verified) or ``synthetic_fixture`` (invented demo
    content, graded as mock downstream). ``embedding_model`` /
    ``embedding_kind`` record which vector space the chunks
    live in, so a provider switch is visible, not silent.
    """

    __tablename__ = "rag_document"

    document_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    source_label: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    embedding_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now
    )
