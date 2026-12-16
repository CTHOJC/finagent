"""Supervisor node (PRD V1.1 sections 8.2, 8.5).

The Supervisor only plans and routes -- it never fetches data or
analyses anything itself. The plan is deterministic from the
requested modules (no LLM call is needed to order three steps),
so Day 4 verification does not depend on the LLM key; the v1
Supervisor prompt is loaded and its version recorded for the
Day 5 LLM-planned variant.

Steps the graph cannot run yet are planned as ``deferred`` with
the reason, never silently dropped. Day 6: review / report are
implemented, so they are ``planned`` like the data routes.
"""

from __future__ import annotations

from app.agents.prompts import PROMPT_VERSION, load_prompt
from app.agents.state import FinAgentState

# PRD 8.5 agent -> internal tools whitelist (Day 4 scope).
_MODULE_TOOLS: dict[str, list[str]] = {
    "market": ["market.get_quote", "market.get_history"],
    "financial": [
        "financial.get_income_statement",
        "financial.get_balance_sheet",
        "financial.get_cash_flow",
        "financial.get_indicators",
    ],
    "news": ["news.search", "news.get_announcements"],
    # Day 12: internal retrieval over uploaded documents, not an
    # MCP tool -- listed so the plan shows what the node may use.
    "rag": ["rag.search"],
}

# Agents implemented by the Day 6 graph, including review /
# report (deterministic Reviewer + LLM review + Report Agent).
_IMPLEMENTED: dict[str, str] = {
    "market": "market",
    "financial": "financial",
    "news": "news",
    "rag": "rag",
}
_DEFERRED_REASON: dict[str, str] = {}

_PLAN_ORDER = ["market", "financial", "news", "rag"]


def build_plan(
    task_id: str, symbol: str, task_type: str, modules: list[str]
) -> dict:
    """Ordered plan for the requested modules, plus the review and
    report steps that close every comprehensive task (Day 6)."""
    steps: list[dict] = []
    for module in _PLAN_ORDER:
        if module not in modules:
            continue
        if module in _IMPLEMENTED:
            steps.append(
                {
                    "name": module,
                    "agent": module,
                    "tools": list(_MODULE_TOOLS[module]),
                    "status": "planned",
                }
            )
        else:
            steps.append(
                {
                    "name": module,
                    "agent": module,
                    "tools": list(_MODULE_TOOLS[module]),
                    "status": "deferred",
                    "reason": _DEFERRED_REASON[module],
                }
            )
    steps.append(
        {"name": "review", "agent": "reviewer",
         "tools": [], "status": "planned"}
    )
    steps.append(
        {"name": "report", "agent": "report",
         "tools": [], "status": "planned"}
    )
    return {
        "task_id": task_id,
        "symbol": symbol,
        "task_type": task_type,
        "prompt_version": PROMPT_VERSION,
        "steps": steps,
    }


def supervisor_node(state: FinAgentState) -> dict:
    """LangGraph node: write the plan into state.

    Loading the prompt here (and failing loudly if it is missing)
    proves the versioned prompt is part of the run, not dead text.
    """
    load_prompt("supervisor")
    plan = build_plan(
        state["task_id"],
        state["symbol"],
        state.get("task_type", "comprehensive"),
        list(state.get("modules") or ["market"]),
    )
    warnings = [
        f"{s['name']} step deferred: {s['reason']}"
        for s in plan["steps"]
        if s["status"] == "deferred" and s["name"] in _DEFERRED_REASON
    ]
    return {"plan": plan, "warnings": warnings}
