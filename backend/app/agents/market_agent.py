"""Market Agent node (PRD V1.1 sections 8.2, 8.5).

Fetches the quote through the MCP Gateway (A -> B -> Mock, so a
Mock answer is labelled ``mock`` and carries no real price) and
builds the structured ``MarketAnalysis`` deterministically from
the returned data. Numbers never come from the LLM: when a key
is configured, the LLM may only draft digit-free prose
observations; otherwise the deterministic summary is used.

A Gateway failure does not crash the graph -- the node returns
status ``failed`` with the upstream error code, records the error
in state, and the graph ends (Day 5 merge adds the retry /
fallback routing). A missing price is ``unavailable`` data, not
a failure: the node succeeds with ``price=None`` and a warning.
"""

from __future__ import annotations

from app.agents.known_events import delisting_notice
from app.agents.llm import draft_prose_with_usage, llm_mode
from app.agents.outputs import MarketAnalysis
from app.agents.pricing import usage_record
from app.agents.state import FinAgentState
from app.core.config import get_settings


def _search_found(gateway, symbol: str, request_id: str,
                  event_sink=None) -> bool | None:
    """Does the stock exist, per ``market.search_stock``?

    Returns True on a match, False on a definitive no_match,
    and None when the search is inconclusive (upstream failure,
    a provider that cannot answer search, or a payload with no
    match signal). None must NOT be read as "not found": an
    upstream failure is not a no-match (PRD 7.4), so the caller
    proceeds to the quote instead of rejecting the stock.
    """
    try:
        result = gateway.call(
            "market.search_stock", {"query": symbol}, request_id,
            **({"event_sink": event_sink} if event_sink else {}),
        )
    except Exception:
        return None
    if not result.success:
        return None
    status = ""
    metadata = getattr(result, "metadata", None)
    if metadata is not None:
        status = str(getattr(metadata, "match_status", None) or "")
    if status == "match":
        return True
    if status == "no_match":
        return False
    results = (result.data or {}).get("results")
    if isinstance(results, list):
        return bool(results)
    return None


def _deterministic_summary(
    symbol: str, name: str, data_mode: str, price: float | None
) -> tuple[str, list[str]]:
    if data_mode == "mock":
        return (
            f"{symbol} 行情取自模拟数据，未接通真实行情，价格不可用。",
            ["行情数据为模拟数据，不可作为真实价格使用。"],
        )
    if price is None:
        return (
            f"{symbol} 已取到行情记录，但未返回可用价格。",
            ["上游未返回可用价格，行情结论暂不可用。"],
        )
    return (
        f"{symbol} 行情已取到。",
        ["行情数据已取到，价格见结构化数据。"],
    )


def market_node(state: FinAgentState, *, gateway=None,
               event_sink=None) -> dict:
    """LangGraph node: quote -> structured MarketAnalysis."""
    from app.services.market import get_gateway

    task_id = state["task_id"]
    symbol = state["symbol"]
    gateway = gateway or get_gateway()
    request_id = f"graph_{task_id}"
    # Day 8 (Eval E18/E19): validate the code before quoting.
    # A definitive search no_match means the stock does not
    # exist -- fail here with stock_not_found so the Report
    # Agent writes no report at all (cases.json: "no report,
    # no invented figures"). An inconclusive search (upstream
    # failure, a provider that cannot answer search) proceeds
    # to the quote exactly as before.
    found = _search_found(gateway, symbol, request_id, event_sink)
    if found is False:
        message = (
            f"no stock matches {symbol} "
            "(market.search_stock returned no_match)"
        )
        return {
            "market_result": None,
            "errors": [
                {"agent": "market", "code": "stock_not_found",
                 "message": message}
            ],
            "warnings": [f"market step failed (stock_not_found): {message}"],
        }
    try:
        result = gateway.call(
            "market.get_quote", {"symbol": symbol}, request_id,
            **({"event_sink": event_sink} if event_sink else {}),
        )
    except Exception as exc:  # provider transport failure etc.
        # A ProviderError carries the upstream code -- pass it
        # through verbatim (PRD 7.5), never flatten it to a generic.
        from app.mcp.types import ProviderError

        code = (
            exc.code if isinstance(exc, ProviderError)
            else "market_fetch_failed"
        )
        return {
            "market_result": None,
            "errors": [
                {"agent": "market", "code": code, "message": str(exc)}
            ],
            "warnings": [f"market step failed ({code}): {exc}"],
        }
    if not result.success:
        code = (result.error or {}).get("code") or "data_source_unavailable"
        message = (result.error or {}).get("message") or "market data unavailable"
        return {
            "market_result": None,
            "errors": [
                {"agent": "market", "code": code, "message": message}
            ],
            "warnings": [f"market step failed ({code}): {message}"],
        }

    data = dict(result.data or {})
    data.pop("ok", None)
    raw_price = data.get("price")
    price = float(raw_price) if isinstance(raw_price, (int, float)) else None
    data_mode = result.metadata.data_mode
    name = str(data.get("name") or "")
    summary, observations = _deterministic_summary(
        symbol, name, data_mode, price
    )

    warnings: list[str] = []
    usage_records: list[dict] = []
    # LLM prose only when a real key is configured; any digit in
    # the draft rejects it (see llm.draft_observations). A call
    # failure on the primary model falls back once to the fallback
    # model (PRD 8.4) and the downgrade is recorded in warnings.
    # Day 7: the call's token usage is recorded even when the
    # draft is rejected -- the tokens were still spent.
    settings = get_settings()
    if llm_mode(settings) == "live":
        drafted, downgraded, usage = draft_prose_with_usage(
            settings,
            prompt_name="market",
            user_payload=(
                f"symbol={symbol} data_mode={data_mode} "
                f"provider={result.provider}; write observations "
                "with no digits."
            ),
        )
        usage_records.append(usage_record("market", usage))
        if drafted:
            observations = drafted
        if downgraded:
            warnings.append(
                "LLM downgraded to fallback model "
                f"{settings.llm_fallback_model}"
            )

    if data_mode == "mock":
        warnings.append("quote is simulated data (data_mode=mock); price is None")
    if price is None and data_mode != "mock":
        warnings.append("quote returned no usable price")

    # Day 8 (Eval E20): a stock on record as delisted is stated
    # plainly, with the decision and last trading day -- the
    # quote stays None and no live price is ever presented.
    # The summary/observations carry only dates (the Reviewer
    # skips dates), so no number here needs grounding.
    notice = delisting_notice(symbol)
    if notice:
        summary = (
            f"{symbol} 已退市：深交所终止上市决定"
            f"（{notice['decision_date']}），最后交易日"
            f"{notice['last_trading_day']}，价格不可用。"
        )
        observations = [
            "该股票已终止上市，报告不含实时行情。"
        ] + list(observations)
        warnings.append(
            f"delisted: {symbol} 终止上市"
            f"（决定 {notice['decision_date']}，最后交易日"
            f"{notice['last_trading_day']}）"
        )

    analysis = MarketAnalysis(
        symbol=symbol,
        name=name,
        price=price,
        data_mode=data_mode,
        source=result.provider,
        data_timestamp=result.metadata.data_timestamp,
        retrieved_at=result.metadata.retrieved_at,
        delisting_notice=notice,
        summary=summary,
        observations=observations,
        warnings=warnings,
    )
    agent_result = analysis.to_agent_result(task_id)
    evidence = list(agent_result.evidence)
    if notice:
        # The notice itself is traceable evidence: its source
        # and decision date, not a quote.
        evidence.append(
            {
                "source": notice["source"],
                "data_timestamp": notice["decision_date"],
                "retrieved_at": result.metadata.retrieved_at,
                "reference": "delisting_notice",
            }
        )
    return {
        "market_result": analysis.model_dump(),
        "evidence": evidence,
        "warnings": warnings,
        "data_mode": data_mode,
        "usage_records": usage_records,
    }
