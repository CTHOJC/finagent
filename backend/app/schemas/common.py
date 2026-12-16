"""Shared response shapes (PRD V1.1 sections 3.3, 10.3, 11.3)."""

from pydantic import BaseModel, Field


class ApiErrorBody(BaseModel):
    code: str
    message: str
    request_id: str


class HealthResponse(BaseModel):
    """GET /health. Dependency values: ok / degraded / unknown / down.

    Day 8: /health fills these with live checks (app/core/health.py);
    "unknown" remains only for a dependency that cannot be checked
    (e.g. the worker when its broker is down). The default factory
    below is only the shape fallback -- never report ok unchecked.
    """

    status: str = Field(description="ok when the API itself responds")
    app: str = "finagent"
    dependencies: dict[str, str] = Field(
        default_factory=lambda: {
            "mysql": "unknown",
            "redis": "unknown",
            "celery_worker": "unknown",
            "mcp_provider": "unknown",
        }
    )
