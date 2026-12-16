"""Stock search / quote schemas (PRD V1.1 section 11.3)."""

from pydantic import BaseModel, Field


class StockSearchItem(BaseModel):
    symbol: str = Field(examples=["600519.SH"])
    name: str = Field(examples=["贵州茅台"])
    exchange: str = Field(examples=["SSE"])


class StockSearchResponse(BaseModel):
    items: list[StockSearchItem] = Field(default_factory=list)


class QuoteMetadata(BaseModel):
    source: str
    data_timestamp: str | None = Field(
        default=None, description="ISO 8601, time the data itself refers to"
    )
    retrieved_at: str | None = Field(
        default=None, description="ISO 8601, time this system fetched the data"
    )
    is_delayed: bool = True
    data_mode: str = Field(default="real", description="real / mock / mixed")


class QuoteResponse(BaseModel):
    symbol: str
    name: str
    quote: dict = Field(default_factory=dict)
    metadata: QuoteMetadata
