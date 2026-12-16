"""Structured agent outputs (PRD V1.1 sections 8.3-8.4).

Every agent returns the same envelope -- ``status`` is
``success`` / ``unavailable`` / ``failed`` -- and every number in
an analysis must come from fetched evidence, never from the LLM:
the Market Agent builds ``MarketAnalysis`` deterministically from
the Gateway result, and any LLM-drafted prose is only accepted
when it contains no digits at all (see ``app/agents/llm.py``).
A Mock quote therefore keeps ``price=None`` all the way through.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AgentResult(BaseModel):
    """Uniform per-agent output (PRD 8.3)."""

    task_id: str
    symbol: str
    agent: str
    status: Literal["success", "unavailable", "failed"]
    summary: str
    data: dict = Field(default_factory=dict)
    evidence: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class MarketAnalysis(BaseModel):
    """Market Agent structured output.

    ``price`` is ``None`` when the quote carries no real price
    (Mock mode) -- a missing price is reported as missing, never
    invented. ``observations`` are prose only; any numeric claim
    belongs in ``data`` with its evidence entry.
    """

    symbol: str
    name: str = ""
    price: float | None = None
    data_mode: str = Field(description="real / mock / mixed")
    source: str = ""
    data_timestamp: str | None = None
    retrieved_at: str | None = None
    # Day 8: a delisting notice from app.agents.known_events,
    # when the stock is on record as delisted. None means "no
    # delisting on record", never "listed and trading". The
    # Report Agent states it plainly; the quote stays None.
    delisting_notice: dict | None = None
    summary: str
    observations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def to_agent_result(self, task_id: str) -> AgentResult:
        return AgentResult(
            task_id=task_id,
            symbol=self.symbol,
            agent="market",
            status="success",
            summary=self.summary,
            data=self.model_dump(),
            evidence=[
                {
                    "source": self.source,
                    "data_timestamp": self.data_timestamp,
                    "retrieved_at": self.retrieved_at,
                    "reference": "market.get_quote",
                }
            ],
            warnings=list(self.warnings),
        )


class FinancialAnalysis(BaseModel):
    """Financial Agent structured output (PRD 8.5).

    ``status`` is ``success`` when a financial report was fetched,
    ``unavailable`` when the data source does not support it (the
    Day 5 state for Mock / unmapped tools -- no figures are
    invented to fill the gap), and ``failed`` on an upstream error.
    No financial figure is parsed out of an unmapped payload shape
    yet (registry status ``partial``): the structured ``data`` holds
    the raw payload for the Day 6 Reviewer to trace, and the
    summary says only that a report was retrieved.
    """

    symbol: str
    status: Literal["success", "unavailable", "failed"] = "success"
    data_mode: str = Field(description="real / mock / mixed")
    source: str = ""
    data_timestamp: str | None = None
    retrieved_at: str | None = None
    summary: str
    observations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    data: dict = Field(default_factory=dict)

    def to_agent_result(self, task_id: str) -> AgentResult:
        return AgentResult(
            task_id=task_id,
            symbol=self.symbol,
            agent="financial",
            status=self.status,
            summary=self.summary,
            data=dict(self.data),
            evidence=(
                [
                    {
                        "source": self.source,
                        "data_timestamp": self.data_timestamp,
                        "retrieved_at": self.retrieved_at,
                        "reference": "financial.get_income_statement",
                    }
                ]
                if self.status == "success"
                else []
            ),
            warnings=list(self.warnings),
            error=self.error,
        )


class NewsAnalysis(BaseModel):
    """News Agent structured output (PRD 8.5). Same status contract
    as ``FinancialAnalysis``: ``unavailable`` when no announcement
    source answers, never a fabricated headline."""

    symbol: str
    status: Literal["success", "unavailable", "failed"] = "success"
    data_mode: str = Field(description="real / mock / mixed")
    source: str = ""
    data_timestamp: str | None = None
    retrieved_at: str | None = None
    summary: str
    observations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    data: dict = Field(default_factory=dict)

    def to_agent_result(self, task_id: str) -> AgentResult:
        return AgentResult(
            task_id=task_id,
            symbol=self.symbol,
            agent="news",
            status=self.status,
            summary=self.summary,
            data=dict(self.data),
            evidence=(
                [
                    {
                        "source": self.source,
                        "data_timestamp": self.data_timestamp,
                        "retrieved_at": self.retrieved_at,
                        "reference": "news.get_announcements",
                    }
                ]
                if self.status == "success"
                else []
            ),
            warnings=list(self.warnings),
            error=self.error,
        )


class RagAnalysis(BaseModel):
    """RAG Agent structured output (Day 12, PRD 8.5 P1).

    ``data.citations`` carries the retrieved chunks verbatim
    (document, page, excerpt, score, source label) and
    ``data.cited_numbers`` every numeric value extracted from
    those excerpts, so the deterministic Reviewer can ground
    any number quoted in ``observations`` against the citation
    itself. Observations are cited excerpts, never LLM prose:
    this agent makes no LLM call, so it cannot paraphrase a
    figure into existence. ``status`` is ``unavailable`` when
    no document is indexed for the symbol or no chunk clears
    the score threshold -- stated plainly, never backfilled.
    """

    symbol: str
    status: Literal["success", "unavailable", "failed"] = "success"
    data_mode: str = Field(
        description="user_upload / synthetic_fixture / unknown"
    )
    source: str = ""
    data_timestamp: str | None = None
    retrieved_at: str | None = None
    summary: str
    observations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    data: dict = Field(default_factory=dict)

    def to_agent_result(self, task_id: str) -> AgentResult:
        return AgentResult(
            task_id=task_id,
            symbol=self.symbol,
            agent="rag",
            status=self.status,
            summary=self.summary,
            data=dict(self.data),
            evidence=list(self.data.get("evidence") or []),
            warnings=list(self.warnings),
            error=self.error,
        )
