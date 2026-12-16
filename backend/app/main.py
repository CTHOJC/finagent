"""FinAgent FastAPI application entrypoint.

JSON API only: this backend never renders HTML and never serves
frontend static files (PRD V1.1 section 3.1). All business routes
live under /api/v1; /health is the only top-level route.
"""

import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api import analysis, mcp_admin, rag, reports, stocks, tasks
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.health import check_dependencies
from app.core.logging import get_logger, setup_logging
from app.schemas.common import HealthResponse

settings = get_settings()
setup_logging(settings.log_level)
logger = get_logger(__name__)

app = FastAPI(title="FinAgent API", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization", "Idempotency-Key", "X-Request-Id"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response


register_exception_handlers(app)

api_v1 = FastAPI(title="FinAgent API v1")
# The v1 routes live on this mounted sub-app, which has its own
# exception-handler table: handlers registered only on the outer
# app never see ApiError raised inside /api/v1 (it came back as a
# bare 500 until Day 3 wired the first ApiError-raising endpoint).
register_exception_handlers(api_v1)
api_v1.include_router(stocks.router)
api_v1.include_router(analysis.router)
api_v1.include_router(tasks.router)
api_v1.include_router(reports.router)
api_v1.include_router(mcp_admin.router)
api_v1.include_router(rag.router)
app.mount("/api/v1", api_v1)


@app.get("/health", response_model=HealthResponse, tags=["health"])
def health() -> HealthResponse:
    """Liveness + dependency status.

    Day 8: dependencies are live-checked (app/core/health.py) instead
    of the Day 1 "unknown" placeholders. "ok" is only reported for a
    dependency that actually answered; see health.py for the exact
    rules, including "unknown" for the worker when its broker is down.
    """
    logger.info("health check")
    return HealthResponse(status="ok", dependencies=check_dependencies())
