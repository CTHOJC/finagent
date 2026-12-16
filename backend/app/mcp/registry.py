"""Tool Registry: internal tool name -> native provider tool name.

Verified against docs/MCP_SPIKE_DAY2.md (2026-11-17 09:01-09:12):
ashare-mcp imported 30/30 tools and its Streamable HTTP transport
worked, but no live data was returned, so mappings below are
*structural* (tool exists, signature known) rather than live-proven.
cn-financial-mcp is NOT registered: it crashes at import/registration
on this stack (mcp 1.9.0 / 2.x), so it has no mapping at all.

``status`` values: "verified_structure" (import + transport checked,
live data still pending), "partial" (native tool exists but its
return shape is not yet mapped), "unavailable" (no native tool).
"""

from __future__ import annotations

from app.mcp.types import INTERNAL_TOOLS, ProviderError

# internal tool -> (ashare native tool, status)
_ASHARE_MAP: dict[str, tuple[str, str]] = {
    "market.search_stock": ("search", "verified_structure"),
    "market.get_quote": ("get_realtime_quote", "verified_structure"),
    "market.get_history": ("get_daily_kline", "verified_structure"),
    "financial.get_income_statement": ("get_financial_report", "partial"),
    "financial.get_balance_sheet": ("get_financial_report", "partial"),
    "financial.get_cash_flow": ("get_financial_report", "partial"),
    "news.get_announcements": ("get_announcements", "partial"),
}


class ToolRegistry:
    """Resolves an internal tool to a provider's native tool."""

    def __init__(self, mapping: dict[str, tuple[str, str]] | None = None) -> None:
        self._mapping = dict(_ASHARE_MAP if mapping is None else mapping)

    def resolve(self, internal_tool: str) -> tuple[str, str]:
        """Return (native_tool, status) or raise ``ProviderError``
        with code ``unavailable`` -- never silently map to the wrong
        tool, and never return an empty success for an unmapped tool."""
        if internal_tool not in INTERNAL_TOOLS:
            raise ProviderError(
                "bad_request", f"unknown internal tool: {internal_tool}"
            )
        entry = self._mapping.get(internal_tool)
        if entry is None:
            raise ProviderError(
                "unavailable", f"no provider tool mapped for {internal_tool}"
            )
        return entry

    def list_tools(self) -> list[dict[str, str]]:
        return [
            {"internal": name, "native": native, "status": status}
            for name, (native, status) in sorted(self._mapping.items())
        ]
