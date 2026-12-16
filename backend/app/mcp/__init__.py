"""MCP Gateway + Providers (Day 2).

See docs/MCP_INTEGRATION.md: ashare-mcp passed structural
verification on 2026-11-17 but live data was NOT obtained (Eastmoney
rate limit on this machine's egress IP); cn-financial-mcp is
unavailable on this stack. The Gateway therefore ships with the
A -> B -> Mock fallback chain, circuit breaker and audit log, and
contract tests that prove the chain -- live snapshots stay pending
until a retest on a different egress network succeeds.
"""

from app.mcp.gateway import Gateway
from app.mcp.providers import (
    AkshareDirectProvider,
    AshareMCPProvider,
    MockProvider,
)
from app.mcp.registry import ToolRegistry
from app.mcp.types import ProviderError, ToolMetadata, ToolResult

__all__ = [
    "AkshareDirectProvider",
    "AshareMCPProvider",
    "Gateway",
    "MockProvider",
    "ProviderError",
    "ToolMetadata",
    "ToolResult",
    "ToolRegistry",
]
