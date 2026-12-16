"""Report schemas (PRD V1.1 sections 9.2, 11.3)."""

from pydantic import BaseModel, Field

DISCLAIMER = "本报告仅用于信息整理与研究演示，不构成投资建议。"


class ReportSection(BaseModel):
    title: str
    content: str
    available: bool = True
    unavailable_reason: str | None = None


class EvidenceItem(BaseModel):
    source: str
    data_timestamp: str | None = None
    retrieved_at: str | None = None
    reference: str | None = None


class ReportResponse(BaseModel):
    report_id: str
    task_id: str
    symbol: str
    title: str
    summary: str
    sections: list[ReportSection] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    disclaimer: str = DISCLAIMER
