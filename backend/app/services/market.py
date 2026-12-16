"""Market service: stock search / quote via the MCP Gateway.

Day 2 left these endpoints as placeholders; Day 3 wires them to
``market.search_stock`` / ``market.get_quote`` (Provider A -> B ->
Mock). The Gateway result's ``data_mode`` (real / mock) and
``retrieved_at`` are propagated into the API response -- a Mock
answer is labelled mock and its quote price stays ``None``, so it
can never be mistaken for a real market price. An upstream failure
is a 502 with the upstream error code, never an empty success.
"""

from __future__ import annotations

from functools import lru_cache

from app.core.config import get_settings
from app.core.exceptions import ApiError
from app.mcp.gateway import Gateway
from app.schemas.stock import QuoteMetadata, QuoteResponse, StockSearchItem


@lru_cache
def get_gateway() -> Gateway:
    """One Gateway per process, so circuit-breaker state survives
    across requests. Providers come from settings only (no URL
    configured -> Provider A is omitted, chain is B -> Mock)."""
    settings = get_settings()
    return Gateway(
        base_url=settings.mcp_provider_a_url,
        token=settings.mcp_provider_a_token,
        timeout_seconds=settings.mcp_timeout_seconds,
    )


def search_stocks(query: str, request_id: str) -> list[StockSearchItem]:
    result = get_gateway().call(
        "market.search_stock", {"query": query}, request_id
    )
    if not result.success:
        code = (result.error or {}).get("code") or "data_source_unavailable"
        message = (result.error or {}).get("message") or "market data unavailable"
        raise ApiError(code, message, status_code=502)
    items = []
    for row in (result.data or {}).get("results") or []:
        if not isinstance(row, dict):
            continue
        items.append(
            StockSearchItem(
                symbol=str(row.get("symbol") or ""),
                name=str(row.get("name") or ""),
                exchange=str(row.get("exchange") or ""),
            )
        )
    return items


def get_quote(symbol: str, request_id: str) -> QuoteResponse:
    result = get_gateway().call(
        "market.get_quote", {"symbol": symbol}, request_id
    )
    if not result.success:
        code = (result.error or {}).get("code") or "data_source_unavailable"
        message = (result.error or {}).get("message") or "market data unavailable"
        raise ApiError(code, message, status_code=502)
    data = dict(result.data or {})
    data.pop("ok", None)
    return QuoteResponse(
        symbol=symbol,
        name=str(data.get("name") or ""),
        quote=data,
        metadata=QuoteMetadata(
            source=result.provider,
            data_timestamp=result.metadata.data_timestamp,
            retrieved_at=result.metadata.retrieved_at,
            is_delayed=True,
            data_mode=result.metadata.data_mode,
        ),
    )
