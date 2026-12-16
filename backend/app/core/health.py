"""Dependency health checks (Day 8 observability, PRD V1.1 section 11.3).

``GET /health`` reports the API itself plus four dependencies. The
rules are deliberately conservative -- a check never reports "ok"
for something it did not actually verify:

- mysql: ``SELECT 1`` on a short-lived engine (2 s connect timeout)
  -> "ok" / "down". Never "unknown": a configured database either
  answers or it does not.
- redis: ``PING`` with a 2 s socket timeout -> "ok" / "down".
- celery_worker: "unknown" when the broker is unreachable (a dead
  broker and a dead worker cannot be distinguished, and probing
  Celery while the broker is down would hang in kombu retries);
  otherwise Celery ``inspect ping`` -> "ok" when at least one
  worker answers, "down" when none does.
- mcp_provider: aggregate of ``Gateway.health()``. Mock alone is
  never "ok": with no live provider configured the chain is
  Mock-only and the value is "degraded"; a configured Provider A
  that answers is "ok"; a configured A that is down/degraded is
  "degraded" (Mock still serves). Provider B is a stub and stays
  "unknown" -- it must not raise the aggregate. Note that Provider
  A's own ``health()`` does a live HTTP probe (5 s timeout), so
  /health can take up to ~5 s when A is configured but hanging;
  with no A URL configured there is no network call at all.
"""

from __future__ import annotations

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_ALLOWED = ("ok", "degraded", "unknown", "down")


def _redis_ping(url: str, timeout_seconds: float) -> bool:
    """True when a redis:// URL answers PING within the timeout."""
    try:
        import redis
    except ImportError:
        return False
    client = redis.Redis.from_url(
        url,
        socket_connect_timeout=timeout_seconds,
        socket_timeout=timeout_seconds,
    )
    return bool(client.ping())


def check_database(
    database_url: str | None = None, timeout_seconds: float = 2.0
) -> str:
    """"ok" when the configured database answers SELECT 1, else "down"."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    url = database_url if database_url is not None else get_settings().database_url
    connect_args: dict = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    else:
        # pymysql connect timeout; sqlite3.connect takes no such kwarg.
        connect_args["connect_timeout"] = timeout_seconds
    engine = create_engine(url, connect_args=connect_args, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:  # noqa: BLE001 -- health must never raise
        logger.info("health: database check failed: %s", type(exc).__name__)
        return "down"
    finally:
        engine.dispose()


def check_redis(redis_url: str | None = None, timeout_seconds: float = 2.0) -> str:
    """"ok" when Redis answers PING, "down" when it does not."""
    url = redis_url if redis_url is not None else get_settings().redis_url
    try:
        return "ok" if _redis_ping(url, timeout_seconds) else "down"
    except Exception as exc:  # noqa: BLE001 -- health must never raise
        logger.info("health: redis check failed: %s", type(exc).__name__)
        return "down"


def check_celery_worker(
    broker_url: str | None = None, timeout_seconds: float = 2.0
) -> str:
    """Worker status via Celery inspect ping.

    "unknown" when the broker is unreachable or is not redis://
    (nothing can be concluded about the worker then); "ok" when at
    least one worker answers; "down" when the broker answers but
    no worker does.
    """
    url = broker_url if broker_url is not None else get_settings().celery_broker_url
    if not url.startswith("redis://"):
        return "unknown"
    try:
        if not _redis_ping(url, timeout_seconds):
            return "unknown"
        from app.worker.celery_app import celery_app

        replies = celery_app.control.inspect(timeout=timeout_seconds).ping()
        return "ok" if replies else "down"
    except Exception as exc:  # noqa: BLE001 -- health must never raise
        logger.info("health: celery check failed: %s", type(exc).__name__)
        return "unknown"


def check_mcp_provider() -> str:
    """Aggregate of the shared Gateway's per-provider health.

    "ok" only when a configured live provider (Provider A) answers;
    "degraded" when the chain is Mock-only or A is down/degraded;
    "unknown" only when the Gateway itself cannot be read.
    """
    try:
        from app.services.market import get_gateway

        per_provider = get_gateway().health()
    except Exception as exc:  # noqa: BLE001 -- health must never raise
        logger.info("health: mcp check failed: %s", type(exc).__name__)
        return "unknown"
    live_status = (per_provider.get("ashare_mcp") or {}).get("status")
    if live_status == "ok":
        return "ok"
    if live_status in ("down", "degraded"):
        return "degraded"
    # No live provider configured (A omitted): B is a stub, Mock serves.
    return "degraded"


def check_dependencies() -> dict[str, str]:
    """All four dependency statuses, in HealthResponse key order."""
    return {
        "mysql": check_database(),
        "redis": check_redis(),
        "celery_worker": check_celery_worker(),
        "mcp_provider": check_mcp_provider(),
    }
