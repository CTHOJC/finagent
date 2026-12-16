"""Report query (PRD V1.1 sections 9.2, 11.3).

Day 6: GET /reports/{report_id} reads the persisted
``analysis_report`` row the Celery worker wrote after the
Report Agent assembled it. Unknown id -> 404 REPORT_NOT_FOUND.
The response shape is the ReportResponse schema (PRD 11.3):
sections, evidence, warnings and the fixed disclaimer.
"""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.exceptions import ApiError
from app.models import AnalysisReport
from app.schemas.report import (
    DISCLAIMER,
    EvidenceItem,
    ReportResponse,
    ReportSection,
)

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/{report_id}", response_model=ReportResponse)
def get_report(
    report_id: str, db: Session = Depends(get_db)
) -> ReportResponse:
    row = (
        db.query(AnalysisReport)
        .filter(AnalysisReport.report_id == report_id)
        .first()
    )
    if row is None:
        raise ApiError(
            "REPORT_NOT_FOUND", f"report not found: {report_id}",
            status_code=404,
        )
    content = row.content_json or {}
    sections = [
        ReportSection(
            title=str(s.get("title", "")),
            content=str(s.get("content", "")),
            available=bool(s.get("available", True)),
            unavailable_reason=s.get("unavailable_reason"),
        )
        for s in (content.get("sections") or [])
        if isinstance(s, dict)
    ]
    evidence = [
        EvidenceItem(
            source=str(e.get("source", "")),
            data_timestamp=e.get("data_timestamp"),
            retrieved_at=e.get("retrieved_at"),
            reference=e.get("reference"),
        )
        for e in (content.get("evidence") or [])
        if isinstance(e, dict)
    ]
    return ReportResponse(
        report_id=row.report_id,
        task_id=row.task_id,
        symbol=row.symbol,
        title=row.title,
        summary=row.summary,
        sections=sections,
        evidence=evidence,
        warnings=list(content.get("warnings") or []),
        disclaimer=str(content.get("disclaimer") or DISCLAIMER),
    )
