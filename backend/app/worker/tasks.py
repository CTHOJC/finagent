"""Celery task definitions (PRD V1.1 sections 6.1, 6.2, 13 Day 3).

The worker runs as its own docker-compose service, sharing only
the network with the API service. No task logic runs in the API
process -- the API only creates the ``agent_task`` row and
dispatches; this module owns the state transitions.

Dispatch caveat, measured 2026-11-18: calling ``.delay()`` while
the Redis broker is down blocks ~19s in kombu retries before
raising. ``dispatch_analysis_task`` therefore pings the broker
first (1s timeout) and raises ``DispatchError`` fast instead; the
API records that as a ``dispatch_failed`` event and leaves the
task PENDING rather than hanging the request.

Day 6 scope of ``run_analysis``: the LangGraph workflow
(supervisor + market / financial / news in parallel + merge +
deterministic Reviewer + LLM review + Report Agent) runs via
``app.agents.run_single_stock``; its three results are
persisted on the task row (``market_result_json`` /
``financial_result_json`` / ``news_result_json``), the report
is persisted as an ``analysis_report`` row, and the task moves
to SUCCEEDED at 100% (review 80 / report 95). Day 7 adds the
per-task LLM cost (Alembic 006): token counts + ``cost_usd``
from the graph's usage records, persisted even when the task
later fails, so Eval can measure cost per task. A review that
fails the deterministic check does NOT fail the task -- the
ungrounded numbers are downgraded in the report and the task
still succeeds with warnings; only a missing review / report
(a graph that did not finish) fails it. The timeout sweep
(``recover_stale_tasks``) reclaims it if the worker never
finishes.
"""

from __future__ import annotations

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models import AnalysisReport
from app.worker.celery_app import celery_app


class DispatchError(Exception):
    """Celery dispatch failed (typically: broker unreachable)."""


def _broker_reachable(timeout_seconds: float = 1.0) -> bool:
    """Fast pre-check so a dead broker fails dispatch in ~1s
    instead of kombu's ~19s retry loop. Only implemented for
    redis:// brokers; any other broker URL is assumed reachable
    and left to Celery."""
    url = get_settings().celery_broker_url
    if not url.startswith("redis://"):
        return True
    try:
        import redis

        client = redis.Redis.from_url(
            url, socket_connect_timeout=timeout_seconds, socket_timeout=timeout_seconds
        )
        return bool(client.ping())
    except Exception:
        return False


def dispatch_analysis_task(
    task_id: str, symbol: str, task_type: str, modules: list[str]
) -> str | None:
    """Publish ``finagent.run_analysis``; return the Celery task id.

    Raises DispatchError fast when the broker is unreachable.
    """
    if not _broker_reachable():
        raise DispatchError(
            "Celery broker unreachable at "
            f"{get_settings().celery_broker_url}; task stays PENDING"
        )
    result = run_analysis.apply_async(
        args=[task_id, symbol, task_type, list(modules)], retry=False
    )
    return result.id


@celery_app.task(name="finagent.ping", bind=True, max_retries=0)
def ping(self) -> dict:
    return {"status": "ok", "task_id": self.request.id}


@celery_app.task(
    name="finagent.run_analysis",
    bind=True,
    max_retries=0,
    time_limit=600,
    soft_time_limit=540,
)
def run_analysis(self, task_id: str, symbol: str, task_type: str, modules: list[str]) -> dict:
    """Day 6 worker: run the LangGraph workflow (supervisor +
    market / financial / news in parallel + merge + deterministic
    Reviewer + LLM review + Report Agent) and persist its three
    agent results plus the assembled report.

    Idempotent on re-delivery: a task that is not PENDING is left
    alone and its current status is returned.
    """
    from app.agents import run_single_stock
    from app.agents.pricing import summarize_usage
    from app.services import task_service

    db = SessionLocal()
    try:
        task = db.query(task_service.AgentTask).filter(
            task_service.AgentTask.task_id == task_id
        ).first()
        if task is None:
            return {"status": "not_found", "task_id": task_id}
        if task.status != "PENDING":
            return {"status": task.status, "task_id": task_id}
        task_service.transition(db, task, "RUNNING", progress=0, current_step="plan")

        # Day 12 SSE: graph progress events land in the same
        # append-only event log the JSON endpoint polls, so the
        # SSE stream and the polling view can never disagree.
        # The sink is called from parallel agent threads (tool
        # events), hence the lock + a session per event.
        import threading

        sink_lock = threading.Lock()

        def event_sink(event_type, step, message):
            with sink_lock:
                sink_db = SessionLocal()
                try:
                    task_service.add_event(
                        sink_db, task_id, event_type,
                        step=step, message=message,
                    )
                finally:
                    sink_db.close()

        try:
            state = run_single_stock(
                task_id, symbol, task_type, modules,
                event_sink=event_sink,
            )
        except Exception as exc:
            task_service.update_step(db, task, "plan", "failed", message=str(exc))
            task_service.transition(
                db, task, "FAILED", error=f"graph run failed: {exc}"
            )
            return {"status": "FAILED", "task_id": task_id, "error": str(exc)}
        plan = state.get("plan") or {}
        # Day 7: persist the per-task LLM cost (Alembic 006).
        # Recomputed here from the per-call usage records rather
        # than trusting the report node's state fields, so a task
        # that fails before the report still records the spend
        # it already made. No records (mock mode, no LLM call)
        # means zero tokens and $0.00; an unpriced model leaves
        # cost_usd NULL with the reason in cost_basis.
        cost_summary = summarize_usage(state.get("usage_records") or [])
        task.prompt_tokens = cost_summary["prompt_tokens"]
        task.completion_tokens = cost_summary["completion_tokens"]
        task.total_tokens = cost_summary["total_tokens"]
        task.cost_usd = cost_summary["cost_usd"]
        task.cost_basis = cost_summary["pricing_basis"]
        task.llm_models_json = cost_summary["models"] or None
        task_service.update_step(
            db, task, "plan", "completed",
            message=(
                f"plan for {symbol} ({task_type}): "
                f"{len(plan.get('steps') or [])} steps"
            ),
        )
        market_result = state.get("market_result") or {}
        financial_result = state.get("financial_result") or {}
        news_result = state.get("news_result") or {}
        rag_result = state.get("rag_result") or {}
        merge_result = state.get("merge_result") or {}
        if not market_result and not financial_result and not news_result and not rag_result:
            errors = state.get("errors") or []
            detail = "; ".join(
                str(e.get("message") or e) for e in errors
            ) or "no agent step produced a result"
            task_service.update_step(db, task, "market", "failed", message=detail)
            task_service.transition(
                db, task, "FAILED", error=f"graph produced no result: {detail}"
            )
            return {"status": "FAILED", "task_id": task_id, "error": detail}
        # Day 4/5 acceptance: the agent results are persisted on
        # the task row (Alembic 003/004), not just returned in
        # memory. An "unavailable" result is still persisted -- it
        # is a recorded outcome, not a missing one.
        task.market_result_json = market_result or None
        task.financial_result_json = financial_result or None
        task.news_result_json = news_result or None
        task.rag_result_json = rag_result or None
        if market_result:
            task_service.update_step(
                db, task, "market", "completed",
                message=(
                    f"quote via {market_result.get('source')} "
                    f"(data_mode={market_result.get('data_mode')})"
                ),
            )
        for step_name, result in (
            ("financial", financial_result),
            ("news", news_result),
            ("rag", rag_result),
        ):
            if not result:
                # Module was not requested: leave the step pending
                # rather than claiming it ran.
                continue
            status = str(result.get("status") or "failed")
            if status == "success":
                task_service.update_step(
                    db, task, step_name, "completed",
                    message=(
                        f"{step_name} via {result.get('source')} "
                        f"(data_mode={result.get('data_mode')})"
                    ),
                )
            elif status == "unavailable":
                task_service.update_step(
                    db, task, step_name, "skipped",
                    message=(
                        f"{step_name} unavailable: "
                        f"{result.get('error') or result.get('summary')}"
                    ),
                )
            else:
                task_service.update_step(
                    db, task, step_name, "failed",
                    message=str(
                        result.get("error") or result.get("summary") or status
                    ),
                )
        # Day 6: review / report. A deterministic review that
        # fails (``passed`` False) does not fail the task -- the
        # ungrounded numbers are downgraded inside the report
        # and the task succeeds with warnings. Only a missing
        # review or report (the graph did not finish) fails it.
        review_result = state.get("review_result") or {}
        report = state.get("report") or {}
        if not review_result or not report:
            # Surface the graph's own error (e.g. stock_not_found
            # for an invalid code) instead of the generic text,
            # so a FAILED task says why it failed.
            graph_errors = state.get("errors") or []
            detail = "; ".join(
                str(e.get("message") or e) for e in graph_errors
            ) or "graph produced no review or report"
            task_service.update_step(
                db, task, "review", "failed",
                message=detail,
            )
            task_service.transition(
                db, task, "FAILED",
                error=detail,
            )
            return {"status": "FAILED", "task_id": task_id,
                    "error": detail}
        task_service.update_step(
            db, task, "review", "completed",
            message=(
                f"review passed={review_result.get('passed')} "
                f"checked={review_result.get('checked_numbers')} "
                f"grounded={review_result.get('grounded')} "
                f"quality={review_result.get('quality_grade')}"
            ),
        )
        # One report per task: a worker re-delivery must not
        # create a second report row for the same task.
        report_id = str(report.get("report_id") or "")
        existing = (
            db.query(AnalysisReport)
            .filter(AnalysisReport.task_id == task_id)
            .first()
        )
        if existing is None:
            db.add(AnalysisReport(
                report_id=report_id,
                task_id=task_id,
                symbol=symbol,
                title=str(report.get("title") or ""),
                content_json=dict(report),
                summary=str(report.get("summary") or ""),
                warnings_json=list(report.get("warnings") or []),
                review_json=dict(review_result),
            ))
        task_service.update_step(
            db, task, "report", "completed",
            message=f"report {report_id} generated",
        )
        db.add(task_service.AgentTaskEvent(
            task_id=task_id,
            event_type="report_generated",
            message=f"report {report_id} generated",
        ))
        task_service.transition(db, task, "SUCCEEDED", progress=100)
        return {
            "status": "SUCCEEDED",
            "task_id": task_id,
            "progress": 100,
            "report_id": report_id,
        }
    finally:
        db.close()


@celery_app.task(name="finagent.recover_stale_tasks", bind=True, max_retries=0)
def recover_stale_tasks(self) -> dict:
    """Timeout sweep (PRD 12): reclaim RUNNING tasks stuck longer
    than the Celery hard limit. Run on a beat schedule once one
    exists; until then it is callable manually."""
    from app.services import task_service

    db = SessionLocal()
    try:
        recovered = task_service.recover_stale_tasks(db)
        return {"recovered": len(recovered),
                "task_ids": [t.task_id for t in recovered]}
    finally:
        db.close()
