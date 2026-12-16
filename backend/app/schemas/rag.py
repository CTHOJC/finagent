"""RAG document / search schemas (Day 12, PRD 6.1 / 8.5).

``source_label`` and ``embedding_kind`` are part of the
contract, not decoration: a synthetic fixture must stay
labelled synthetic and lexical retrieval must stay labelled
lexical, all the way to the frontend.
"""

from pydantic import BaseModel, Field


class RagDocumentResponse(BaseModel):
    document_id: str
    symbol: str
    title: str
    filename: str
    source_label: str  # user_upload | synthetic_fixture
    storage_backend: str  # local | minio
    page_count: int
    chunk_count: int
    embedding_model: str
    embedding_kind: str  # semantic | lexical
    created_at: str


class RagSearchRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=20)
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=4, ge=1, le=20)


class RagCitation(BaseModel):
    document_id: str
    title: str
    filename: str
    symbol: str
    page: int
    chunk_index: int
    excerpt: str
    score: float
    source_label: str
    embedding_kind: str


class RagSearchResponse(BaseModel):
    symbol: str
    query: str
    embedding_model: str
    embedding_kind: str
    citations: list[RagCitation] = Field(default_factory=list)
