"""MCP Gateway: fallback chain, circuit breaker, audit log.

PRD V1.1 section 7.1-7.2: calls go A -> B -> Mock, every fallback
is recorded (never silent), and a provider that fails 3 times in a
row is circuit-broken for 60 seconds so the gateway goes straight
to the next provider. Each call is audited with tool name,
provider, duration, success and error code -- the audit entries
are what the Day 2 contract tests and the admin MCP status page
read. No live network call is made by this module itself; providers
own their transport.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from app.core.logging import get_logger
from app.mcp.providers import Provider, default_providers
from app.mcp.registry import ToolRegistry
from app.mcp.types import ProviderError, ToolMetadata, ToolResult

logger = get_logger(__name__)

CIRCUIT_FAILURE_THRESHOLD = 3
CIRCUIT_COOLDOWN_SECONDS = 60.0
_AUDIT_MAX = 100


class CircuitBreaker:
    def __init__(
        self,
        threshold: int = CIRCUIT_FAILURE_THRESHOLD,
        cooldown_seconds: float = CIRCUIT_COOLDOWN_SECONDS,
    ) -> None:
        self.threshold = threshold
        self.cooldown_seconds = cooldown_seconds
        self.consecutive_failures = 0
        self.opened_until: float = 0.0

    def is_open(self, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if self.opened_until and now < self.opened_until:
            return True
        if self.opened_until and now >= self.opened_until:
            self.opened_until = 0.0
            self.consecutive_failures = 0
        return False

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.opened_until = 0.0

    def record_failure(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.threshold:
            self.opened_until = now + self.cooldown_seconds

    @property
    def state(self) -> str:
        return "open" if self.is_open() else "closed"


class Gateway:
    def __init__(
        self,
        providers: list[Provider] | None = None,
        registry: ToolRegistry | None = None,
        *,
        base_url: str = "",
        token: str = "",
        timeout_seconds: float = 15.0,
    ) -> None:
        self.providers = (
            list(providers)
            if providers is not None
            else default_providers(base_url, token, timeout_seconds)
        )
        self.registry = registry or ToolRegistry()
        self._breakers: dict[str, CircuitBreaker] = {
            p.name: CircuitBreaker() for p in self.providers
        }
        self.audit_log: list[dict] = []

    # -- audit -----------------------------------------------------
    def _audit(
        self,
        *,
        tool_name: str,
        provider: str,
        request_id: str,
        success: bool,
        duration_ms: float,
        error_code: str | None = None,
        fallback_chain: list[str] | None = None,
    ) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "tool_name": tool_name,
            "provider": provider,
            "request_id": request_id,
            "success": success,
            "duration_ms": round(duration_ms, 2),
            "error_code": error_code,
            "fallback_chain": list(fallback_chain or []),
        }
        self.audit_log.append(entry)
        if len(self.audit_log) > _AUDIT_MAX:
            self.audit_log = self.audit_log[-_AUDIT_MAX:]
        logger.info(
            "mcp call %s via %s success=%s",
            tool_name,
            provider,
            success,
            extra={
                "request_id": request_id,
                "tool_name": tool_name,
                "provider": provider,
            },
        )

    @staticmethod
    def _emit(event_sink, event_type: str, step: str, message: str) -> None:
        if event_sink is None:
            return
        try:
            event_sink(event_type, step, message)
        except Exception:
            pass  # observer only; never break the tool call

    # -- calls -----------------------------------------------------
    def call(
        self, tool_name: str, params: dict, request_id: str,
        event_sink=None,
    ) -> ToolResult:
        """Try providers in order; return the first success, or a
        failure result carrying the last error code. Upstream
        failures are NOT converted into empty successes.

        Day 12: ``event_sink(event_type, step, message)`` is an
        optional observer for SSE (tool_called / tool_completed).
        It is called synchronously and must be thread-safe --
        parallel agents share one Gateway. A sink exception must
        never break the tool call, so it is swallowed here; the
        audit log remains the record of truth."""
        self.registry.resolve(tool_name)  # raises ProviderError if unmapped
        step = tool_name.split(".", 1)[0]
        self._emit(event_sink, "tool_called", step,
                   f"tool {tool_name} called")
        attempted: list[str] = []
        last_error: ProviderError | None = None
        for provider in self.providers:
            breaker = self._breakers[provider.name]
            if breaker.is_open():
                attempted.append(f"{provider.name}(circuit_open)")
                continue
            attempted.append(provider.name)
            started = time.monotonic()
            try:
                result = provider.call(tool_name, dict(params), request_id)
            except ProviderError as exc:
                breaker.record_failure()
                last_error = exc
                self._audit(
                    tool_name=tool_name,
                    provider=provider.name,
                    request_id=request_id,
                    success=False,
                    duration_ms=(time.monotonic() - started) * 1000,
                    error_code=exc.code,
                    fallback_chain=attempted,
                )
                continue
            breaker.record_success()
            duration_ms = (time.monotonic() - started) * 1000
            result.metadata.fallback_chain = attempted
            self._audit(
                tool_name=tool_name,
                provider=provider.name,
                request_id=request_id,
                # Audit the tool's own success, not just "a provider
                # answered": a provider returning success=False (e.g.
                # Mock for a tool it has no fixture for) must still
                # count as a failed call, exactly as the exception
                # path below does. Otherwise the Eval tool-success
                # rate would silently inflate.
                success=bool(result.success),
                duration_ms=duration_ms,
                fallback_chain=attempted,
            )
            self._emit(
                event_sink, "tool_completed", step,
                f"tool {tool_name} via {result.provider} "
                f"success={bool(result.success)}",
            )
            return result
        code = last_error.code if last_error else "all_providers_unavailable"
        message = (
            last_error.message if last_error else "no provider available"
        )
        self._audit(
            tool_name=tool_name,
            provider="gateway",
            request_id=request_id,
            success=False,
            duration_ms=0,
            error_code=code,
            fallback_chain=attempted,
        )
        self._emit(
            event_sink, "tool_completed", step,
            f"tool {tool_name} failed ({code})",
        )
        return ToolResult(
            success=False,
            tool_name=tool_name,
            provider="gateway",
            request_id=request_id,
            data={},
            metadata=ToolMetadata(
                source="gateway",
                retrieved_at=datetime.now(timezone.utc).isoformat(),
                fallback_chain=attempted,
            ),
            error={"code": code, "message": message},
        )

    def health(self) -> dict[str, dict[str, str]]:
        return {
            p.name: {
                "status": p.health(),
                "circuit": self._breakers[p.name].state,
            }
            for p in self.providers
        }
