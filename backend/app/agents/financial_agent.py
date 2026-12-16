"""Financial Agent node (PRD V1.1 sections 8.2, 8.5).

Fetches a financial report through the MCP Gateway
(``financial.get_income_statement`` -> ashare
``get_financial_report``) and builds the structured
``FinancialAnalysis`` deterministically. The report payload shape
is not yet mapped (registry status ``partial``), so no figure is
extracted from it -- the summary only says a report was
retrieved, and the raw payload stays in ``data`` for the Day 6
Reviewer to trace.

Status contract (PRD 8.3): ``unavailable`` when the tool is
unmapped or the provider has no fixture (the Day 5 Mock state),
``failed`` on any other upstream error. Either way no financial
figure is invented. A module that was not requested is a no-op:
the node returns an empty update and leaves ``financial_result``
as ``None``, so the Merge node can tell "not requested" apart
from "unavailable".
"""

from __future__ import annotations

from app.agents.llm import draft_prose_with_usage, llm_mode
from app.agents.outputs import FinancialAnalysis
from app.agents.pricing import usage_record
from app.agents.state import FinAgentState
from app.core.config import get_settings
from app.mcp.types import ProviderError

_UNAVAILABLE_CODES = {"unavailable", "provider_unavailable"}


def _unavailable_result(symbol: str, code: str, message: str, data_mode: str = "unknown") -> FinancialAnalysis:
    summary = f"{symbol} 财务数据暂不可用：{message}"
    return FinancialAnalysis(
        symbol=symbol,
        status="unavailable",
        data_mode=data_mode,
        summary=summary,
        warnings=[summary],
        error=code,
    )


def _failed_result(symbol: str, code: str, message: str) -> FinancialAnalysis:
    summary = f"{symbol} 财务数据获取失败：{message}"
    return FinancialAnalysis(
        symbol=symbol,
        status="failed",
        data_mode="unknown",
        summary=summary,
        warnings=[summary],
        error=code,
    )


def financial_node(state: FinAgentState, *, gateway=None,
               event_sink=None) -> dict:
    """LangGraph node: financial report -> structured FinancialAnalysis."""
    from app.services.market import get_gateway

    if "financial" not in (state.get("modules") or []):
        return {}
    task_id = state["task_id"]
    symbol = state["symbol"]
    gateway = gateway or get_gateway()
    request_id = f"graph_{task_id}"
    try:
        result = gateway.call(
            "financial.get_income_statement", {"symbol": symbol}, request_id,
            **({"event_sink": event_sink} if event_sink else {}),
        )
    except Exception as exc:
        code = (
            exc.code if isinstance(exc, ProviderError) else "financial_fetch_failed"
        )
        if code in _UNAVAILABLE_CODES:
            analysis = _unavailable_result(symbol, code, str(exc))
            return {
                "financial_result": analysis.model_dump(),
                "warnings": list(analysis.warnings),
            }
        analysis = _failed_result(symbol, code, str(exc))
        return {
            "financial_result": analysis.model_dump(),
            "errors": [
                {"agent": "financial", "code": code, "message": str(exc)}
            ],
            "warnings": list(analysis.warnings),
        }
    if not result.success:
        code = (result.error or {}).get("code") or "data_source_unavailable"
        message = (result.error or {}).get("message") or "financial data unavailable"
        if code in _UNAVAILABLE_CODES:
            analysis = _unavailable_result(
                symbol, code, message, result.metadata.data_mode
            )
            return {
                "financial_result": analysis.model_dump(),
                "warnings": list(analysis.warnings),
            }
        analysis = _failed_result(symbol, code, message)
        return {
            "financial_result": analysis.model_dump(),
            "errors": [{"agent": "financial", "code": code, "message": message}],
            "warnings": list(analysis.warnings),
        }

    data = dict(result.data or {})
    data.pop("ok", None)
    if not data:
        analysis = _unavailable_result(
            symbol, "no_data", "上游返回了空的财务报告", result.metadata.data_mode
        )
        return {
            "financial_result": analysis.model_dump(),
            "warnings": list(analysis.warnings),
        }

    data_mode = result.metadata.data_mode
    summary = f"{symbol} 财务报告已取到。"
    observations = ["财务数据已取到，详见结构化数据。"]
    warnings: list[str] = []
    usage_records: list[dict] = []
    settings = get_settings()
    if llm_mode(settings) == "live":
        drafted, downgraded, usage = draft_prose_with_usage(
            settings,
            prompt_name="financial",
            user_payload=(
                f"symbol={symbol} data_mode={data_mode} "
                f"provider={result.provider}; write observations "
                "with no digits."
            ),
        )
        # Day 7: record the spend even when the draft is rejected.
        usage_records.append(usage_record("financial", usage))
        if drafted:
            observations = drafted
        if downgraded:
            warnings.append(
                "LLM downgraded to fallback model "
                f"{settings.llm_fallback_model}"
            )

    analysis = FinancialAnalysis(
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
        "financial_result": analysis.model_dump(),
        "evidence": agent_result.evidence,
        "warnings": warnings,
        "usage_records": usage_records,
    }
