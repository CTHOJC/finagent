"""Merge node (PRD V1.1 section 8.2, Day 5).

Runs after the parallel Market / Financial / News fan-out and
reconciles the three results. Failure isolation: one agent's
failure or unavailability never discards another agent's result
-- each result keeps its own status, evidence was already
accumulated through the ``add`` reducer, and the merge only
derives the combined ``data_mode`` and a per-agent status map.

``data_mode`` is computed here, not by the parallel nodes: three
nodes writing the same plain string field would race, so the
merge (which runs after all of them) is the single writer.
``real`` + ``mock`` mixes to ``mixed``; a single mode wins when
all successful results share it; no successful result leaves
``unknown``.
"""

from __future__ import annotations

from app.agents.state import FinAgentState

_AGENT_FIELDS = (
    ("market", "market_result"),
    ("financial", "financial_result"),
    ("news", "news_result"),
    ("rag", "rag_result"),
)

# Day 12: data_mode describes the market-data chain (real /
# mock / mixed). RAG document provenance (user_upload /
# synthetic_fixture) is a different axis, recorded on the rag
# result and its evidence; folding it into data_mode would
# turn every mock-market + uploaded-document run "mixed" and
# blur the Mock labelling the report depends on.
_DATA_MODE_AGENTS = {"market", "financial", "news"}


def _agent_status(state: FinAgentState, name: str, field: str) -> str:
    modules = list(state.get("modules") or [])
    if name not in modules:
        return "skipped"
    result = state.get(field)  # type: ignore[literal-required]
    if result is None:
        # The node ran but produced nothing (e.g. an uncaught
        # exception escaped the node) -- treat as failed, not as
        # a silent success.
        return "failed"
    if name == "market":
        # MarketAnalysis carries no status field (Day 4 shape);
        # a present result is a success.
        return "success"
    return str(result.get("status") or "failed")


def merge_node(state: FinAgentState) -> dict:
    """LangGraph node: reconcile the three parallel results."""
    statuses: dict[str, str] = {}
    modes: set[str] = set()
    warnings: list[str] = []
    for name, field in _AGENT_FIELDS:
        status = _agent_status(state, name, field)
        statuses[name] = status
        result = state.get(field)  # type: ignore[literal-required]
        if (
            status == "success"
            and name in _DATA_MODE_AGENTS
            and isinstance(result, dict)
        ):
            mode = str(result.get("data_mode") or "unknown")
            if mode != "unknown":
                modes.add(mode)
        if status == "unavailable":
            reason = ""
            if isinstance(result, dict):
                reason = str(result.get("error") or result.get("summary") or "")
            warnings.append(
                f"{name} unavailable"
                + (f": {reason}" if reason else "")
                + " -- reported as missing, not filled in."
            )
        elif status == "failed":
            reason = ""
            if isinstance(result, dict):
                reason = str(result.get("error") or result.get("summary") or "")
            warnings.append(
                f"{name} failed"
                + (f": {reason}" if reason else "")
                + " -- other agents' results are kept."
            )

    if not modes:
        data_mode = "unknown"
    elif modes == {"mock"}:
        data_mode = "mock"
    elif modes == {"real"}:
        data_mode = "real"
    else:
        data_mode = "mixed"

    merge_result = {
        "statuses": statuses,
        "data_mode": data_mode,
        "available": [n for n, s in statuses.items() if s == "success"],
        "unavailable": [n for n, s in statuses.items() if s == "unavailable"],
        "failed": [n for n, s in statuses.items() if s == "failed"],
        "skipped": [n for n, s in statuses.items() if s == "skipped"],
    }
    return {
        "merge_result": merge_result,
        "data_mode": data_mode,
        "warnings": warnings,
    }
