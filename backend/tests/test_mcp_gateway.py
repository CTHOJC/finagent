"""Day 2 MCP Gateway contract tests (PRD V1.1 section 7).

No live network is used: the ashare provider is driven through
httpx.MockTransport, and the fallback chain is driven through stub
providers. What these tests prove is the *contract* -- fallback
order, error-code passthrough, and the upstream-failure vs
no-match distinction -- not that live data flows. Live snapshots
remain pending (see docs/MCP_SPIKE_DAY2.md).
"""

import json

import httpx
import pytest

from app.mcp.gateway import Gateway
from app.mcp.providers import (
    AkshareDirectProvider,
    AshareMCPProvider,
    MockProvider,
)
from app.mcp.registry import ToolRegistry
from app.mcp.types import ProviderError


class FailingProvider:
    name = "failing"

    def __init__(self) -> None:
        self.calls = 0

    def call(self, internal_tool, params, request_id):
        self.calls += 1
        raise ProviderError(
            "data_source_unavailable", "upstream rate-limited", self.name
        )

    def health(self):
        return "down"


def _ashare_transport(payload_text: str):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "initialize":
            return httpx.Response(
                200,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "protocolVersion": "2025-06-18",
                        "serverInfo": {"name": "ashare-mcp"},
                    },
                },
                headers={"Mcp-Session-Id": "sess-test"},
            )
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"content": [{"type": "text", "text": payload_text}]},
            },
        )

    return httpx.MockTransport(handler)


def _ashare_provider(payload_text: str) -> AshareMCPProvider:
    client = httpx.Client(transport=_ashare_transport(payload_text))
    return AshareMCPProvider("http://localhost:9899", client=client)


def test_fallback_a_b_mock_and_mock_is_labelled():
    gateway = Gateway(
        providers=[
            FailingProvider(),
            AkshareDirectProvider(),
            MockProvider(),
        ]
    )
    result = gateway.call(
        "market.search_stock", {"query": "600519"}, "req_test_1"
    )
    assert result.success is True
    assert result.provider == "mock"
    assert result.metadata.data_mode == "mock"
    assert result.metadata.match_status == "match"
    assert result.metadata.fallback_chain == [
        "failing",
        "akshare_direct",
        "mock",
    ]
    # The fallback was recorded, not silent.
    assert gateway.audit_log[-1]["provider"] == "mock"
    assert any(
        e["error_code"] == "data_source_unavailable" for e in gateway.audit_log
    )


def test_ashare_upstream_failure_is_not_an_empty_success():
    provider = _ashare_provider(
        json.dumps(
            {
                "ok": False,
                "error": "data_source_unavailable",
                "detail": "IP rate-limited",
            }
        )
    )
    with pytest.raises(ProviderError) as excinfo:
        provider.call("market.search_stock", {"query": "贵州茅台"}, "req_test_2")
    assert excinfo.value.code == "data_source_unavailable"


def test_ashare_empty_search_is_no_match_not_failure():
    provider = _ashare_provider(
        json.dumps({"ok": True, "results": []})
    )
    result = provider.call(
        "market.search_stock", {"query": "不存在的股票"}, "req_test_3"
    )
    assert result.success is True
    assert result.data == {"ok": True, "results": []}
    assert result.metadata.match_status == "no_match"


def test_circuit_breaker_opens_after_three_failures():
    failing = FailingProvider()
    gateway = Gateway(providers=[failing])
    for _ in range(3):
        result = gateway.call("market.get_quote", {"symbol": "600519"}, "req_cb")
        assert result.success is False
        assert result.error["code"] == "data_source_unavailable"
    assert failing.calls == 3
    # Fourth call must not hit the provider again: circuit is open.
    result = gateway.call("market.get_quote", {"symbol": "600519"}, "req_cb")
    assert result.success is False
    assert failing.calls == 3
    assert gateway.health()["failing"]["circuit"] == "open"


def test_mock_unavailable_tool_does_not_trip_breaker():
    """Regression (2026-12-11): the Mock provider has no fixture
    for financial/news tools, which is deterministic per-tool
    unavailability -- not a provider outage. Those answers must
    not count as consecutive provider failures: before the fix
    they raised ProviderError, the per-provider breaker opened
    after 3 graph runs, and market search/quote through the same
    Mock provider then failed (flaky 116/119 runs)."""
    gateway = Gateway(providers=[MockProvider()])
    for _ in range(5):
        result = gateway.call(
            "financial.get_income_statement",
            {"symbol": "600519.SH"},
            "req_mock_cb",
        )
        assert result.success is False
        assert result.error["code"] == "unavailable"
        result = gateway.call(
            "news.get_announcements", {"symbol": "600519.SH"}, "req_mock_cb"
        )
        assert result.success is False
        assert result.error["code"] == "unavailable"
    # Market calls through the same provider still work.
    result = gateway.call(
        "market.search_stock", {"query": "600519"}, "req_mock_cb"
    )
    assert result.success is True
    assert result.metadata.match_status == "match"
    assert gateway.health()["mock"]["circuit"] == "closed"


def test_unmapped_tool_is_unavailable_not_empty_success():
    gateway = Gateway(providers=[MockProvider()])
    with pytest.raises(ProviderError) as excinfo:
        gateway.call("quant.calculate_indicators", {}, "req_test_4")
    assert excinfo.value.code == "unavailable"


def test_mock_quote_carries_no_real_price():
    result = MockProvider().call(
        "market.get_quote", {"symbol": "600519"}, "req_test_5"
    )
    assert result.success is True
    assert result.metadata.data_mode == "mock"
    assert result.data["price"] is None


def test_registry_resolves_verified_tools():
    registry = ToolRegistry()
    assert registry.resolve("market.search_stock") == (
        "search",
        "verified_structure",
    )
    assert registry.resolve("market.get_quote") == (
        "get_realtime_quote",
        "verified_structure",
    )


def test_default_client_survives_bracketed_ipv6_no_proxy(monkeypatch):
    """Regression: Day 2 evening retest found httpx.Client() crashes
    when no_proxy contains bracketed IPv6 entries such as [::1]
    (InvalidURL: Invalid port: ':1]'). A provider built without an
    injected client must still construct one."""
    monkeypatch.setenv(
        "NO_PROXY",
        "localhost,127.0.0.1,::1,[::1],198.19.0.1",
    )
    monkeypatch.setenv(
        "no_proxy",
        "localhost,127.0.0.1,::1,[::1],198.19.0.1",
    )
    provider = AshareMCPProvider("http://localhost:9899")
    client = provider._client_or_new()
    assert isinstance(client, httpx.Client)
    client.close()
