"""LangGraph state (PRD V1.1 section 8.3).

The state is the single contract every agent node reads and
writes. ``evidence`` / ``warnings`` / ``errors`` accumulate with
the ``add`` reducer: a later node must never overwrite an earlier
node's evidence, so a number in the final report can always be
traced back to the agent that fetched it.
"""

from __future__ import annotations

from operator import add
from typing import Annotated, TypedDict


class FinAgentState(TypedDict, total=False):
    task_id: str
    symbol: str
    task_type: str
    modules: list[str]
    plan: dict  # Supervisor output: ordered steps with tools
    market_result: dict | None
    financial_result: dict | None
    news_result: dict | None
    rag_result: dict | None  # Day 12 RAG Agent cited chunks
    merge_result: dict | None  # Day 5 Merge node: per-agent statuses + data_mode
    evidence: Annotated[list[dict], add]
    warnings: Annotated[list[str], add]
    review_result: dict | None
    report: dict | None
    errors: Annotated[list[dict], add]
    data_mode: str  # real / mock / mixed / unknown
    # Day 7 cost wiring: one record per LLM call, appended by the
    # node that made the call -- {node, model, prompt_tokens,
    # completion_tokens, total_tokens, calls}. The ``add`` reducer
    # is what makes this safe across the parallel market /
    # financial / news fan-out: three nodes writing the same plain
    # field would race, the way ``data_mode`` would have (see
    # merge.py). The finalized totals + cost are written once by
    # report_node (the last node), from these records.
    usage_records: Annotated[list[dict], add]
    token_usage: dict | None  # summarize_usage() output, minus cost fields
    cost_usd: float | None  # None when a used model has no price on file
    cost_basis: str | None  # pricing tiers + sources, or why cost is unknown


def initial_state(
    task_id: str,
    symbol: str,
    task_type: str = "comprehensive",
    modules: list[str] | None = None,
) -> FinAgentState:
    """Empty state for one single-stock run (Day 4 acceptance:
    a single-stock workflow must be runnable end to end)."""
    return {
        "task_id": task_id,
        "symbol": symbol,
        "task_type": task_type,
        "modules": list(modules or ["market"]),
        "plan": {},
        "market_result": None,
        "financial_result": None,
        "news_result": None,
        "rag_result": None,
        "merge_result": None,
        "evidence": [],
        "warnings": [],
        "review_result": None,
        "report": None,
        "errors": [],
        "data_mode": "unknown",
        "usage_records": [],
        "token_usage": None,
        "cost_usd": None,
        "cost_basis": None,
    }
