"""Pydantic schemas: the single source of truth for the API contract.

Frontend TypeScript types in frontend/src/types/ must stay aligned
with these schemas (PRD V1.1 section 3.1). Contract frozen Day 1;
changes must be recorded in CHANGELOG.md.
"""

from app.schemas.common import ApiErrorBody, HealthResponse
from app.schemas.report import ReportResponse
from app.schemas.stock import QuoteResponse, StockSearchItem, StockSearchResponse
from app.schemas.task import (
    CreateTaskRequest,
    CreateTaskResponse,
    TaskEventResponse,
    TaskStatusResponse,
)

__all__ = [
    "ApiErrorBody",
    "CreateTaskRequest",
    "CreateTaskResponse",
    "HealthResponse",
    "QuoteResponse",
    "ReportResponse",
    "StockSearchItem",
    "StockSearchResponse",
    "TaskEventResponse",
    "TaskStatusResponse",
]
