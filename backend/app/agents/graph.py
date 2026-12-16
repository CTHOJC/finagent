"""LangGraph workflow (PRD V1.1 section 8.2).

Day 6 topology (complete):

    START -> supervisor -> [market ∥ financial ∥ news ∥ rag]
      -> merge -> reviewer -> llm_review -> report -> END

Day 12 adds the RAG Agent to the fan-out (cited announcement /
financial-report chunks; unavailable when no document is
indexed for the symbol). It makes no LLM call.

Day 12 also adds an optional ``event_sink`` for SSE: when the
worker passes one, the graph runs in LangGraph stream mode
and node completions become PRD 11.3 events (plan_created,
agent_started / agent_completed, review_completed; tool
events come from the Gateway sink). Without a sink the graph
is invoked exactly as before -- Eval and tests are untouched.
``task_started`` / ``report_generated`` / ``task_failed`` are
owned by the worker, which knows about persistence.

The deterministic Reviewer runs first (PRD 9.1 first line:
code, not the LLM); the LLM review only adds logic / risk /
wording notes and never rewrites the deterministic verdict;
the Report Agent assembles the ten PRD 9.2 sections from
structured data only. Parallel nodes never write the same
field except through the ``add`` reducers (evidence /
warnings / errors); ``data_mode`` is written only by Merge, so
the fan-out cannot race on it.
"""

from __future__ import annotations

from functools import partial

from langgraph.graph import END, START, StateGraph

from app.agents.financial_agent import financial_node
from app.agents.llm_review import llm_review_node
from app.agents.market_agent import market_node
from app.agents.merge import merge_node
from app.agents.report import report_node
from app.agents.reviewer import reviewer_node
from app.agents.news_agent import news_node
from app.agents.rag_agent import rag_node
from app.agents.state import FinAgentState, initial_state
from app.agents.supervisor import supervisor_node

_AGENT_NODES = ("market", "financial", "news", "rag")


def build_graph(gateway=None, rag_service=None, event_sink=None):
    """Compile the graph. ``gateway`` / ``rag_service`` /
    ``event_sink`` are injectable so tests can run the real
    Mock provider and a tmp-dir knowledge base without
    touching settings."""
    graph = StateGraph(FinAgentState)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node(
        "market", partial(market_node, gateway=gateway,
                          event_sink=event_sink)
    )
    graph.add_node(
        "financial", partial(financial_node, gateway=gateway,
                             event_sink=event_sink)
    )
    graph.add_node(
        "news", partial(news_node, gateway=gateway,
                        event_sink=event_sink)
    )
    graph.add_node("rag", partial(rag_node, rag_service=rag_service))
    graph.add_node("merge", merge_node)
    graph.add_node("reviewer", reviewer_node)
    graph.add_node("llm_review", llm_review_node)
    # Node name is "report_agent", not "report": LangGraph
    # forbids a node name that is already a state key, and the
    # state has a ``report`` field (PRD 8.3).
    graph.add_node("report_agent", report_node)
    graph.add_edge(START, "supervisor")
    graph.add_edge("supervisor", "market")
    graph.add_edge("supervisor", "financial")
    graph.add_edge("supervisor", "news")
    graph.add_edge("supervisor", "rag")
    graph.add_edge("market", "merge")
    graph.add_edge("financial", "merge")
    graph.add_edge("news", "merge")
    graph.add_edge("rag", "merge")
    graph.add_edge("merge", "reviewer")
    graph.add_edge("reviewer", "llm_review")
    graph.add_edge("llm_review", "report_agent")
    graph.add_edge("report_agent", END)
    return graph.compile()


def _emit(event_sink, event_type: str, step: str | None,
          message: str) -> None:
    if event_sink is None:
        return
    try:
        event_sink(event_type, step, message)
    except Exception:
        pass  # observer only; never break the run


def run_single_stock(
    task_id: str,
    symbol: str,
    task_type: str = "comprehensive",
    modules: list[str] | None = None,
    gateway=None,
    rag_service=None,
    event_sink=None,
) -> dict:
    """Run one single-stock workflow and return the final state.

    Day 6 acceptance: the parallel routes run, the
    deterministic Reviewer + LLM review check the results, and
    the Report Agent assembles the ten-section report. A route
    whose data source is unavailable is marked ``unavailable``
    in ``merge_result`` and its report section says so instead
    of being filled in. Persistence of the results is the
    caller's job -- the Celery worker stores them on the
    ``agent_task`` row and the report in ``analysis_report``.

    Day 12: with ``event_sink`` the same graph runs via
    ``graph.stream`` (updates + values) and emits PRD 11.3
    progress events as nodes complete; the returned final
    state is the last ``values`` chunk, identical in shape to
    the invoke path. ``agent_started`` for the parallel routes
    is emitted when the plan lands -- the routes start together
    in the next superstep, so the event order per agent is
    started -> tool events -> completed.
    """
    graph = build_graph(
        gateway=gateway, rag_service=rag_service,
        event_sink=event_sink,
    )
    state = initial_state(task_id, symbol, task_type, modules)
    if event_sink is None:
        return graph.invoke(state)

    requested = [m for m in _AGENT_NODES if m in (modules or [])]
    final_state: dict = {}
    for mode, chunk in graph.stream(
        state, stream_mode=["updates", "values"]
    ):
        if mode == "values":
            final_state = chunk
            continue
        for node, update in (chunk or {}).items():
            if node == "supervisor":
                plan = (update or {}).get("plan") or {}
                _emit(
                    event_sink, "plan_created", "plan",
                    f"plan for {symbol} ({task_type}): "
                    f"{len(plan.get('steps') or [])} steps",
                )
                for agent in requested:
                    _emit(event_sink, "agent_started", agent,
                          f"{agent} agent started")
            elif node in _AGENT_NODES and node in requested:
                result = (update or {}).get(f"{node}_result") or {}
                status = (
                    result.get("status")
                    if isinstance(result, dict) else None
                ) or "completed"
                _emit(event_sink, "agent_completed", node,
                      f"{node} agent {status}")
            elif node == "llm_review":
                review = final_state.get("review_result") or {}
                _emit(
                    event_sink, "review_completed", "review",
                    f"review passed={review.get('passed')} "
                    f"checked={review.get('checked_numbers')} "
                    f"grounded={review.get('grounded')} "
                    f"quality={review.get('quality_grade')}",
                )
    return final_state
