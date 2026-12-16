"""News Agent node (PRD V1.1 sections 8.2, 8.5).

Fetches company announcements through the MCP Gateway
(``news.get_announcements`` -> ashare ``get_announcements``) and
builds the structured ``NewsAnalysis`` deterministically. There
is no ashare news-search tool, so only announcements are fetched
-- the agent never claims a news search ran.

Status contract (PRD 8.3): ``unavailable`` when the tool is
unmapped or the provider has no fixture (the Day 5 Mock state),
``failed`` on any other upstream error. Either way no headline
is invented. A module that was not requested is a no-op.
"""

from __future__ import annotations

from app.agents.llm import draft_prose_with_usage, llm_mode
from app.agents.outputs import NewsAnalysis
from app.agents.pricing import usage_record
from app.agents.state import FinAgentState
from app.core.config import get_settings
from app.mcp.types import ProviderError

_UNAVAILABLE_CODES = {"unavailable", "provider_unavailable"}


def _unavailable_result(symbol: str, code: str, message: str, data_mode: str = "unknown") -> NewsAnalysis:
    summary = f"{symbol} 公告数据暂不可用：{message}"
    return NewsAnalysis(
        symbol=symbol,
        status="unavailable",
        data_mode=data_mode,
        summary=summary,
        warnings=[summary],
        error=code,
    )


def _failed_result(symbol: str, code: str, message: str) -> NewsAnalysis:
    summary = f"{symbol} 公告数据获取失败：{message}"
    return NewsAnalysis(
        symbol=symbol,
        status="failed",
        data_mode="unknown",
        summary=summary,
        warnings=[summary],
        error=code,
    )


def news_node(state: FinAgentState, *, gateway=None,
               event_sink=None) -> dict:
    """LangGraph node: announcements -> structured NewsAnalysis."""
    from app.services.market import get_gateway

    if "news" not in (state.get("modules") or []):
        return {}
    task_id = state["task_id"]
    symbol = state["symbol"]
    gateway = gateway or get_gateway()
    request_id = f"graph_{task_id}"
    try:
        result = gateway.call(
            "news.get_announcements", {"symbol": symbol}, request_id,
            **({"event_sink": event_sink} if event_sink else {}),
        )
    except Exception as exc:
        code = (
            exc.code if isinstance(exc, ProviderError) else "news_fetch_failed"
        )
        if code in _UNAVAILABLE_CODES:
            analysis = _unavailable_result(symbol, code, str(exc))
            return {
                "news_result": analysis.model_dump(),
                "warnings": list(analysis.warnings),
            }
        analysis = _failed_result(symbol, code, str(exc))
        return {
            "news_result": analysis.model_dump(),
            "errors": [{"agent": "news", "code": code, "message": str(exc)}],
            "warnings": list(analysis.warnings),
        }
    if not result.success:
        code = (result.error or {}).get("code") or "data_source_unavailable"
        message = (result.error or {}).get("message") or "news data unavailable"
        if code in _UNAVAILABLE_CODES:
            analysis = _unavailable_result(
                symbol, code, message, result.metadata.data_mode
            )
            return {
                "news_result": analysis.model_dump(),
                "warnings": list(analysis.warnings),
            }
        analysis = _failed_result(symbol, code, message)
        return {
            "news_result": analysis.model_dump(),
            "errors": [{"agent": "news", "code": code, "message": message}],
            "warnings": list(analysis.warnings),
        }

    data = dict(result.data or {})
    data.pop("ok", None)
    if not data:
        analysis = _unavailable_result(
            symbol, "no_data", "上游返回了空的公告列表", result.metadata.data_mode
        )
        return {
            "news_result": analysis.model_dump(),
            "warnings": list(analysis.warnings),
        }

    data_mode = result.metadata.data_mode
    summary = f"{symbol} 公告已取到。"
    observations = ["公告数据已取到，详见结构化数据。"]
    warnings: list[str] = []
    usage_records: list[dict] = []
    settings = get_settings()
    if llm_mode(settings) == "live":
        drafted, downgraded, usage = draft_prose_with_usage(
            settings,
            prompt_name="news",
            user_payload=(
                f"symbol={symbol} data_mode={data_mode} "
                f"provider={result.provider}; write observations "
                "with no digits."
            ),
        )
        # Day 7: record the spend even when the draft is rejected.
        usage_records.append(usage_record("news", usage))
        if drafted:
            observations = drafted
        if downgraded:
            warnings.append(
                "LLM downgraded to fallback model "
                f"{settings.llm_fallback_model}"
            )

    analysis = NewsAnalysis(
        symbol=symbol,
        status="success",
        data_mode=data_mode,
        source=result.provider,
        data_timestamp=result.metadata.data_timestamp,
        retrieved_at=result.metadata.retrieved_at,
        summary=summary,
        observations=observations,
        warnings=warnings,
        data=data,
    )
    agent_result = analysis.to_agent_result(task_id)
    return {
        "news_result": analysis.model_dump(),
        "evidence": agent_result.evidence,
        "warnings": warnings,
        "usage_records": usage_records,
    }
