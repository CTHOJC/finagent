"""Day 6 tests: deterministic Reviewer (PRD V1.1 section 9.1).

No LLM, no network, no database: the Reviewer is pure code
operating on the agent results' structured ``data``. What these
tests prove is the grounding contract -- a number in prose must
match an evidence number within 0.5% (or its % / ratio /
Chinese-unit equivalent), stock codes and dates are not claims,
evidence is graded A-D (A never assigned deterministically),
and a market quote older than 2 trading days is flagged stale.
The LLM second pass (``llm_review``) and the Report Agent are
separate Day 6 steps; here ``llm_review`` stays ``None``.
"""

from copy import deepcopy
from datetime import datetime, timezone

from app.agents.reviewer import (
    extract_numbers,
    grade_evidence,
    review_agent_results,
    reviewer_node,
)

_NOW = datetime(2026, 11, 21, 10, 0, tzinfo=timezone.utc)
_TS = "2026-11-20T15:00:00+08:00"
_RETRIEVED = "2026-11-20T15:05:00+08:00"


def _market(
    *,
    summary: str,
    observations: list[str] | None = None,
    price: float | None = 100.0,
    data: dict | None = None,
    data_timestamp: str | None = _TS,
    source: str = "ashare_mcp",
    data_mode: str = "real",
) -> dict:
    return {
        "symbol": "600519.SH",
        "name": "贵州茅台",
        "price": price,
        "data_mode": data_mode,
        "source": source,
        "data_timestamp": data_timestamp,
        "retrieved_at": _RETRIEVED,
        "summary": summary,
        "observations": observations or [],
        "warnings": [],
        "data": data if data is not None else {"price": price},
    }


def test_grounded_price_passes():
    review = review_agent_results(
        {"market": _market(summary="600519.SH 价格 100.0 元。")}, now=_NOW
    )
    assert review["checked_numbers"] == 1
    assert review["grounded"] == 1
    assert review["ungrounded"] == []
    assert review["passed"] is True


def test_ungrounded_number_is_downgraded_not_kept():
    review = review_agent_results(
        {
            "market": _market(
                summary="营收增长 25%。", data={"price": 100.0}
            )
        },
        now=_NOW,
    )
    assert review["checked_numbers"] == 1
    assert review["grounded"] == 0
    assert len(review["ungrounded"]) == 1
    assert review["ungrounded"][0]["raw"].startswith("25")
    assert "营收增长 25%。" in review["downgraded_claims"]
    assert review["passed"] is False


def test_rounding_tolerance_is_half_a_percent():
    within = review_agent_results(
        {"market": _market(summary="价格 100.4 元。")}, now=_NOW
    )
    assert within["grounded"] == 1
    outside = review_agent_results(
        {"market": _market(summary="价格 101 元。")}, now=_NOW
    )
    assert outside["grounded"] == 0


def test_percentage_grounds_against_ratio():
    review = review_agent_results(
        {
            "market": _market(
                summary="涨幅 1.23%。", data={"change_ratio": 0.0123}
            )
        },
        now=_NOW,
    )
    assert review["grounded"] == 1
    assert review["passed"] is True


def test_chinese_large_unit_grounds():
    review = review_agent_results(
        {
            "market": _market(
                summary="营收 100 亿元。",
                data={"revenue": 10_000_000_000},
            )
        },
        now=_NOW,
    )
    assert review["grounded"] == 1


def test_stock_codes_and_dates_are_not_claims():
    assert extract_numbers("600519.SH 于 2026-11-20 收盘，2025Q3 财报。") == []
    assert extract_numbers("代码 600519，价格 100 元。")[0]["value"] == 100.0


def test_evidence_grades():
    assert grade_evidence({}) == "D"
    assert grade_evidence({"source": "ashare_mcp"}) == "D"
    assert grade_evidence(
        {"source": "mock", "retrieved_at": _RETRIEVED, "data_mode": "mock"}
    ) == "C"
    assert grade_evidence(
        {"source": "ashare_mcp", "retrieved_at": _RETRIEVED}
    ) == "C"  # data_timestamp missing
    assert grade_evidence(
        {
            "source": "ashare_mcp",
            "data_timestamp": _TS,
            "retrieved_at": _RETRIEVED,
        }
    ) == "B"


def test_stale_market_quote_is_flagged():
    stale = review_agent_results(
        {
            "market": _market(
                summary="行情已取到。",
                data_timestamp="2026-11-13T15:00:00+08:00",
            )
        },
        now=_NOW,
    )
    assert any("stale" in w for w in stale["warnings"])
    fresh = review_agent_results(
        {"market": _market(summary="行情已取到。")}, now=_NOW
    )
    assert not any("stale" in w for w in fresh["warnings"])


def test_top_level_price_grounds_market_claim():
    """Wiring regression (Day 6): the graph stores the
    MarketAnalysis dump, which has NO ``data`` key -- its price
    lives at the top level. A market claim must ground against
    that top-level price, not be judged ungrounded for want of
    a ``data`` field."""
    review = review_agent_results(
        {
            "market": {
                "symbol": "600519.SH",
                "name": "贵州茅台",
                "price": 100.0,
                "data_mode": "real",
                "source": "ashare_mcp",
                "data_timestamp": _TS,
                "retrieved_at": _RETRIEVED,
                "summary": "价格 100 元。",
                "observations": [],
                "warnings": [],
            }
        },
        now=_NOW,
    )
    assert review["checked_numbers"] == 1
    assert review["grounded"] == 1
    assert review["passed"] is True


def test_reviewer_node_on_mock_day5_state_passes_with_warnings():
    """The real Day 5 Mock state: digit-free prose, price None,
    financial / news unavailable. Nothing to ground, so the
    deterministic check passes -- but the warnings must still
    record the two unavailable routes for the Report Agent."""
    state = {
        "task_id": "task-day6-1",
        "symbol": "600519.SH",
        "market_result": _market(
            summary="600519.SH 行情取自模拟数据，未接通真实行情，价格不可用。",
            observations=["行情数据为模拟数据，不可作为真实价格使用。"],
            price=None,
            data={"symbol": "600519.SH", "price": None},
            data_timestamp=None,
            source="mock",
            data_mode="mock",
        ),
        "financial_result": {
            "symbol": "600519.SH",
            "status": "unavailable",
            "summary": "600519.SH 财务数据暂不可用",
            "observations": [],
            "data": {},
            "evidence": [],
        },
        "news_result": {
            "symbol": "600519.SH",
            "status": "unavailable",
            "summary": "600519.SH 新闻数据暂不可用",
            "observations": [],
            "data": {},
            "evidence": [],
        },
    }
    before = deepcopy(state)
    update = reviewer_node(state, now=_NOW)
    review = update["review_result"]
    assert review["checked_numbers"] == 0
    assert review["passed"] is True
    assert review["llm_review"] is None
    assert any("financial unavailable" in w for w in review["warnings"])
    assert any("news unavailable" in w for w in review["warnings"])
    assert state == before  # the Reviewer never rewrites agent results
