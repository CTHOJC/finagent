"""Stock search / quote endpoints (PRD V1.1 section 11.3).

Day 3: wired to the MCP Gateway via app.services.market
(Provider A -> B -> Mock). Results carry the Gateway's data_mode:
a Mock answer is labelled mock and its quote price is None.
Upstream failure -> 502 with the upstream error code.
"""

from fastapi import APIRouter, Query, Request

from app.schemas.stock import QuoteResponse, StockSearchResponse
from app.services import market

router = APIRouter(prefix="/stocks", tags=["stocks"])


@router.get("/search", response_model=StockSearchResponse)
def search_stocks(
    request: Request, q: str = Query(min_length=1, max_length=50)
) -> StockSearchResponse:
    """Search stocks by code or name. A genuine no-match returns an
    empty list; an upstream failure is a 502, never an empty list."""
    request_id = getattr(request.state, "request_id", "unknown")
    return StockSearchResponse(items=market.search_stocks(q, request_id))


@router.get("/{symbol}/quote", response_model=QuoteResponse)
def get_quote(request: Request, symbol: str) -> QuoteResponse:
    """Latest available quote for one symbol."""
    request_id = getattr(request.state, "request_id", "unknown")
    return market.get_quote(symbol, request_id)
