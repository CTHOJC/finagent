"""MCP Gateway providers (PRD V1.1 section 7.1-7.5).

Provider A (ashare-mcp, Streamable HTTP): the only third-party
candidate that passed structural verification on 2026-11-17
(30/30 tools imported, /health 200, initialize 200). Live data was
NOT obtained that morning -- Eastmoney rate-limited this machine's
shared egress IP -- so this client is written against the *verified*
envelope (``{"ok": false, "error": <code>, ...}``) and must surface
that failure, never invent data.

Provider B (akshare direct adapter): NOT wired yet. akshare is not
in backend/requirements.txt and its direct call was itself blocked
in the Day 2 spike (baostock fallback login reset). The stub raises
``provider_unavailable`` so the fallback chain is honest and
testable; wiring it is a Day 3 task, not a silent success.

Mock provider: deterministic fixtures for dev联调 only. Every
result carries ``data_mode="mock"`` and no real price -- the quote
fixture deliberately has ``price: None`` so a mock value can never
be mistaken for a market price in a report.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Protocol

import httpx

from app.mcp.registry import ToolRegistry
from app.mcp.types import ProviderError, ToolMetadata, ToolResult

# ashare native tool -> FinAgent internal tool, for result shaping.
_SEARCH_NATIVE = "search"
_QUOTE_NATIVE = "get_realtime_quote"
_HISTORY_NATIVE = "get_daily_kline"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Provider(Protocol):
    name: str

    def call(
        self, internal_tool: str, params: dict, request_id: str
    ) -> ToolResult: ...

    def health(self) -> str: ...


def _metadata(
    provider: str, *, data_mode: str = "real", match_status: str | None = None
) -> ToolMetadata:
    return ToolMetadata(
        source=provider,
        retrieved_at=_now_iso(),
        data_mode=data_mode,
        match_status=match_status,
    )


class AshareMCPProvider:
    """Provider A: CharmYue/ashare-mcp over Streamable HTTP (/mcp).

    Transport (verified 2026-11-17): POST JSON-RPC 2.0 to
    ``{base_url}/mcp`` with ``Authorization: Bearer <token>`` when a
    token is configured; unauthenticated /mcp returns 401. Responses
    may arrive as JSON or as an SSE stream (``text/event-stream``);
    both are parsed. The MCP ``tools/call`` result carries the
    provider payload as a text content block holding JSON.
    """

    name = "ashare_mcp"

    def __init__(
        self,
        base_url: str,
        token: str = "",
        timeout_seconds: float = 15.0,
        client: httpx.Client | None = None,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds
        self._client = client
        self._registry = registry or ToolRegistry()
        self._session_id: str | None = None

    # -- transport -------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _client_or_new(self) -> httpx.Client:
        # trust_env=False: the local no_proxy contains bracketed IPv6
        # entries (e.g. [::1]) that httpx 0.28.1 cannot parse, so a
        # default Client() raises InvalidURL before any request is
        # sent. This client only talks to the local ashare-mcp
        # (localhost, already bypassed by no_proxy); the egress proxy
        # for Eastmoney/baostock lives in the ashare-mcp process, not
        # in this client, so nothing needed is lost.
        return self._client or httpx.Client(
            timeout=self.timeout_seconds, trust_env=False
        )

    def _post_rpc(self, method: str, params: dict) -> dict:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        client = self._client_or_new()
        try:
            resp = client.post(
                f"{self.base_url}/mcp", json=payload, headers=self._headers()
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                "timeout",
                f"ashare-mcp {method} timed out after {self.timeout_seconds}s",
                self.name,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                "data_source_unavailable",
                f"ashare-mcp transport error: {exc}",
                self.name,
                retryable=True,
            ) from exc
        if resp.status_code == 401:
            raise ProviderError(
                "unauthorized", "ashare-mcp rejected the request (401)", self.name
            )
        if resp.status_code >= 400:
            raise ProviderError(
                "data_source_unavailable",
                f"ashare-mcp HTTP {resp.status_code}",
                self.name,
                retryable=True,
            )
        session = resp.headers.get("Mcp-Session-Id")
        if session:
            self._session_id = session
        return self._parse_rpc_response(resp)

    @staticmethod
    def _parse_rpc_response(resp: httpx.Response) -> dict:
        content_type = resp.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:].strip())
            raise ProviderError(
                "data_source_unavailable",
                "ashare-mcp SSE response carried no data frame",
                "ashare_mcp",
                retryable=True,
            )
        return resp.json()

    # -- MCP calls -------------------------------------------------
    def initialize(self) -> dict:
        return self._post_rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "finagent-gateway", "version": "0.1.0"},
            },
        )

    def call(
        self, internal_tool: str, params: dict, request_id: str
    ) -> ToolResult:
        native, _status = self._registry.resolve(internal_tool)
        # initialize is best-effort per session; a failure here is a
        # transport failure, surfaced as data_source_unavailable.
        if self._session_id is None:
            self.initialize()
        result = self._post_rpc(
            "tools/call",
            {"name": native, "arguments": dict(params)},
        )
        return self._shape_result(internal_tool, native, result, request_id)

    def _shape_result(
        self, internal_tool: str, native: str, rpc: dict, request_id: str
    ) -> ToolResult:
        """Unwrap the MCP content block and the ashare envelope.

        ashare returns ``{"ok": false, "error": <code>, "detail": ...}``
        on failure -- that code is passed through verbatim. A
        successful ``search`` with ``results == []`` is a genuine
        no-match *only* when the envelope says ok; see types.py for
        why this distinction cannot be made any stronger upstream.
        """
        if "error" in rpc:
            raise ProviderError(
                "data_source_unavailable",
                f"ashare-mcp JSON-RPC error: {rpc['error']}",
                self.name,
                retryable=True,
            )
        content = (rpc.get("result") or {}).get("content") or []
        text = next(
            (c.get("text", "") for c in content if c.get("type") == "text"), ""
        )
        if not text:
            raise ProviderError(
                "data_source_unavailable",
                "ashare-mcp returned no text content",
                self.name,
                retryable=True,
            )
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                "data_source_unavailable",
                f"ashare-mcp returned non-JSON payload: {exc}",
                self.name,
                retryable=True,
            )
        if isinstance(payload, dict) and payload.get("ok") is False:
            raise ProviderError(
                str(payload.get("error") or "data_source_unavailable"),
                str(payload.get("detail") or payload.get("suggestion") or "upstream failure"),
                self.name,
                retryable=True,
            )
        data = payload if isinstance(payload, dict) else {"value": payload}
        match_status: str | None = None
        if native == _SEARCH_NATIVE:
            results = data.get("results")
            match_status = "no_match" if isinstance(results, list) and not results else "match"
        if native in (_QUOTE_NATIVE, _HISTORY_NATIVE) and not data:
            raise ProviderError(
                "data_source_unavailable",
                f"ashare-mcp returned an empty {native} payload",
                self.name,
                retryable=True,
            )
        return ToolResult(
            success=True,
            tool_name=internal_tool,
            provider=self.name,
            request_id=request_id,
            data=data,
            metadata=_metadata(self.name, match_status=match_status),
        )

    def health(self) -> str:
        if not self.base_url:
            return "unknown"
        client = self._client_or_new()
        try:
            resp = client.get(f"{self.base_url}/health", timeout=5)
            return "ok" if resp.status_code == 200 else "degraded"
        except httpx.HTTPError:
            return "down"


class AkshareDirectProvider:
    """Provider B stub: akshare/tushare direct adapter.

    Raises ``provider_unavailable`` on every call until Day 3 wires
    the adapter (akshare is not yet a backend dependency and the
    Day 2 spike showed its Eastmoney/baostock path blocked on this
    network). The stub exists so the A -> B -> Mock chain can be
    exercised and audited today without pretending B works.
    """

    name = "akshare_direct"

    def call(
        self, internal_tool: str, params: dict, request_id: str
    ) -> ToolResult:
        raise ProviderError(
            "provider_unavailable",
            "akshare direct adapter is not wired yet (Day 3); "
            "see docs/MCP_SPIKE_DAY2.md",
            self.name,
        )

    def health(self) -> str:
        return "unknown"


# Mock search fixtures: the only symbols the Mock provider
# claims to know (suffixed symbol -> listed company name).
# These are the symbols the Day 7 Eval set uses, so a search
# validation step in the Market Agent can tell a real Eval
# symbol from an invalid code even when Provider A is down.
# Anything not listed here is a no_match, never a fabricated
# company. Add a symbol here only for a real listed stock.
_MOCK_KNOWN_STOCKS: dict[str, str] = {
    "600519.SH": "贵州茅台",
    "601318.SH": "中国平安",
    "600036.SH": "招商银行",
    "000001.SZ": "平安银行",
    "000858.SZ": "五粮液",
    "002415.SZ": "海康威视",
    "002230.SZ": "科大讯飞",
    "300059.SZ": "东方财富",
    "002731.SZ": "萃华退",
}


def _mock_search_symbol(query: str, known: dict[str, str]) -> str | None:
    """Resolve a search query to a known suffixed symbol.

    Accepts a bare 6-digit code (``600519``), a suffixed code
    (``600519.SH``, case-insensitive suffix) or a company name
    (``贵州茅台``). Returns None when nothing matches.
    """
    q = (query or "").strip()
    if not q:
        return None
    upper = q.upper()
    if upper in known:
        return upper
    digits = "".join(ch for ch in upper if ch.isdigit())
    if len(digits) == 6:
        for symbol in known:
            if symbol.split(".")[0] == digits:
                # A bare code matches only when the query carried
                # no (wrong) suffix: "600519.SZ" must not match
                # 600519.SH.
                if "." not in q or upper == symbol:
                    return symbol
    for symbol, name in known.items():
        if q == name:
            return symbol
    return None


class MockProvider:
    """Third-level fallback for dev联调 only. Deterministic, labelled
    ``data_mode="mock"``, and never carries a real price."""

    name = "mock"

    def call(
        self, internal_tool: str, params: dict, request_id: str
    ) -> ToolResult:
        if internal_tool == "market.search_stock":
            # Mock only knows the fixtures below (real listed
            # names, public knowledge). Anything else is a
            # genuine no_match -- never an invented company.
            # The 002731.SZ entry is a *listed* code in this
            # fixture: it exists, it is delisted, and the
            # delisting itself is surfaced by the Market Agent
            # from app.agents.known_events, not by search.
            known = _MOCK_KNOWN_STOCKS
            q = str(params.get("query") or params.get("symbol") or "").strip()
            symbol = _mock_search_symbol(q, known)
            if symbol is not None:
                data: dict = {
                    "results": [
                        {
                            "symbol": symbol,
                            "name": f"{known[symbol]}（模拟数据）",
                            "exchange": "SSE" if symbol.endswith(".SH") else "SZSE",
                        }
                    ]
                }
                match_status = "match"
            else:
                data = {"results": []}
                match_status = "no_match"
            return ToolResult(
                success=True,
                tool_name=internal_tool,
                provider=self.name,
                request_id=request_id,
                data=data,
                metadata=_metadata(
                    self.name, data_mode="mock", match_status=match_status
                ),
            )
        if internal_tool == "market.get_quote":
            symbol = str(params.get("symbol") or "")
            return ToolResult(
                success=True,
                tool_name=internal_tool,
                provider=self.name,
                request_id=request_id,
                data={
                    "symbol": symbol,
                    "price": None,
                    "note": "simulated data -- not a real market price",
                },
                metadata=_metadata(self.name, data_mode="mock"),
            )
        if internal_tool == "market.get_history":
            return ToolResult(
                success=True,
                tool_name=internal_tool,
                provider=self.name,
                request_id=request_id,
                data={"klines": [], "note": "simulated data -- no real history"},
                metadata=_metadata(self.name, data_mode="mock"),
            )
        # No fixture for this tool: answer with an honest failure
        # result instead of raising. Raising ProviderError here is
        # a product bug, not a test artifact: the Gateway's circuit
        # breaker counts every ProviderError as a consecutive
        # failure *of the whole provider*, and financial/news are
        # unavailable by design in Mock mode, so after 3 graph
        # runs the breaker opens and takes down the market calls
        # the same Mock provider does serve (flaky 116/119 runs
        # found 2026-12-11). A returned failure result is handled
        # by the agents exactly like the gateway-converted one,
        # and the audit still records success=False (see
        # gateway.call), so Eval tool-success numbers do not move.
        return ToolResult(
            success=False,
            tool_name=internal_tool,
            provider=self.name,
            request_id=request_id,
            data={},
            metadata=_metadata(self.name, data_mode="mock"),
            error={
                "code": "unavailable",
                "message": f"mock provider has no fixture for {internal_tool}",
            },
        )

    def health(self) -> str:
        return "ok"


def default_providers(
    base_url: str = "", token: str = "", timeout_seconds: float = 15.0
) -> list[Provider]:
    """A -> B -> Mock, in PRD 7.1 order. With no Provider A URL
    configured, A is omitted rather than fabricated."""
    providers: list[Provider] = []
    if base_url:
        providers.append(AshareMCPProvider(base_url, token, timeout_seconds))
    providers.append(AkshareDirectProvider())
    providers.append(MockProvider())
    return providers
