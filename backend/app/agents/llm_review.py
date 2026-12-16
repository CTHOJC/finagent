"""LLM review -- the second line of PRD 9.1 (Day 6).

Runs after the deterministic ``reviewer_node`` and fills
``review_result["llm_review"]``. It only reviews logic
consistency, missing risks and over-confident wording; it never
re-derives numbers and never changes the deterministic verdict
(``passed`` / ``ungrounded`` / ``downgraded_claims`` stay
exactly as the code computed them).

In mock mode (no key) there is no LLM call: ``llm_review``
records ``available: False`` with the reason, and the
deterministic review stands alone. In live mode the call reuses
``app.agents.llm.draft_prose_with_usage`` (prompt ``reviewer``,
digit-free observations, one model fallback on a call failure,
recorded in warnings); its token usage is appended to
``usage_records`` so the Day 7 cost total includes the review. A failed or digit-rejected draft also leaves
``llm_review`` unavailable instead of failing the graph -- the
report is still assembled from the deterministic review.
"""

from __future__ import annotations

import json

from app.agents.llm import draft_prose_with_usage, llm_mode
from app.agents.pricing import usage_record
from app.agents.state import FinAgentState
from app.core.config import get_settings


def _review_payload(state: FinAgentState) -> str:
    """Compact JSON for the reviewer prompt: deterministic
    findings plus the per-agent summaries it must judge."""
    review = state.get("review_result") or {}
    summaries: dict[str, str] = {}
    observations: dict[str, list[str]] = {}
    for agent in ("market", "financial", "news"):
        result = state.get(f"{agent}_result")  # type: ignore[literal-required]
        if not isinstance(result, dict):
            continue
        summaries[agent] = str(result.get("summary") or "")
        observations[agent] = [
            str(o) for o in (result.get("observations") or [])
        ]
    return json.dumps(
        {
            "symbol": state.get("symbol"),
            "data_mode": state.get("data_mode"),
            "deterministic": {
                "checked_numbers": review.get("checked_numbers"),
                "grounded": review.get("grounded"),
                "ungrounded_count": len(review.get("ungrounded") or []),
                "quality_grade": review.get("quality_grade"),
                "warnings": review.get("warnings") or [],
            },
            "summaries": summaries,
            "observations": observations,
            "downgraded_claims": review.get("downgraded_claims") or [],
        },
        ensure_ascii=False,
    )


def llm_review_node(state: FinAgentState) -> dict:
    """LangGraph node: LLM second pass after the deterministic
    review. Returns a fresh ``review_result`` (a copy with
    ``llm_review`` filled) -- the deterministic fields are
    never rewritten here."""
    review = dict(state.get("review_result") or {})
    settings = get_settings()
    if llm_mode(settings) != "live":
        review["llm_review"] = {
            "available": False,
            "reason": "no LLM key configured (mock mode)",
            "observations": [],
            "model": None,
            "downgraded": False,
        }
        return {"review_result": review}
    observations, downgraded, usage = draft_prose_with_usage(
        settings,
        prompt_name="reviewer",
        user_payload=_review_payload(state),
    )
    # Day 7: the review call's tokens count toward the task
    # total even when the draft is rejected -- the spend
    # happened. ``usage_record`` is appended in both branches.
    record = usage_record("llm_review", usage)
    if observations is None:
        review["llm_review"] = {
            "available": False,
            "reason": "LLM review call failed or draft rejected; "
            "deterministic review stands alone",
            "observations": [],
            "model": None,
            "downgraded": downgraded,
        }
        return {
            "review_result": review,
            "warnings": ["LLM review unavailable; deterministic review only"],
            "usage_records": [record],
        }
    review["llm_review"] = {
        "available": True,
        "observations": observations,
        "model": settings.llm_model,
        "downgraded": downgraded,
    }
    warnings = (
        ["LLM review downgraded to fallback model "
         f"{settings.llm_fallback_model}"]
        if downgraded
        else []
    )
    return {"review_result": review, "warnings": warnings,
            "usage_records": [record]}
