"""MCP Gateway shared types (PRD V1.1 section 7.3-7.4).

Internal tool names are FinAgent's own contract, not third-party
native tool names. The unified call result follows PRD 7.4:
``success / tool_name / provider / request_id / data / metadata /
error``. ``metadata.data_mode`` is ``real`` or ``mock`` and must be
propagated to any report built from the data.

One distinction is load-bearing (see docs/MCP_SPIKE_DAY2.md):
ashare-mcp's ``search`` returns an empty list both when nothing
matches AND when the upstream fails silently. FinAgent therefore
never treats an empty search result as proof a stock does not
exist: an upstream failure is a ``ProviderError`` (success=False),
while a genuinely empty upstream success is success=True with
``metadata.match_status == "no_match"``.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

# Internal tools (PRD 7.3). Only the first three are in Day 2 scope;
# financial / news tools return ``unavailable`` until a provider
# proves them with a live snapshot.
INTERNAL_TOOLS: tuple[str, ...] = (
    "market.search_stock",
    "market.get_quote",
    "market.get_history",
    "financial.get_income_statement",
    "financial.get_balance_sheet",
    "financial.get_cash_flow",
    "financial.get_indicators",
    "news.search",
    "news.get_announcements",
    "quant.calculate_indicators",
)


class ProviderError(Exception):
    """A provider call failed. ``code`` is passed through from the
    upstream when it supplies one (e.g. ashare's
    ``data_source_unavailable`` / ``bad_request``), so callers and
    reports can tell a rate limit from a bad request."""

    def __init__(
        self,
        code: str,
        message: str,
        provider: str = "",
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.provider = provider
        self.retryable = retryable


class ToolMetadata(BaseModel):
    source: str
    retrieved_at: str | None = None
    data_timestamp: str | None = None
    is_cached: bool = False
    is_delayed: bool = True
    schema_version: str = "1.0"
    data_mode: str = Field(default="real", description="real / mock")
    # Which providers were tried, in order, and which one answered.
    fallback_chain: list[str] = Field(default_factory=list)
    # "match" | "no_match" | None. Only set for search-like tools.
    match_status: str | None = None


class ToolResult(BaseModel):
    success: bool
    tool_name: str
    provider: str
    request_id: str
    data: dict = Field(default_factory=dict)
    metadata: ToolMetadata
    error: dict | None = None
