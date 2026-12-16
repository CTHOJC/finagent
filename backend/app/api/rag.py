"""RAG document management + search (Day 12, PRD 6.1 / 8.5).

Upload a small number of announcement / financial-report PDFs
(.txt/.md accepted for fixtures), list / delete them, and run
a citation search. The RAG Agent uses the same service inside
the graph; this API is the management + demo surface.

Errors are honest: an unparseable PDF, an oversize upload, or
an embedding provider that cannot run here (e.g. the semantic
model weights are not downloaded) is a 4xx/503 with the
reason, never an empty success.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import ApiError
from app.models import RagDocument
from app.rag.chunking import DocumentParseError
from app.rag.embeddings import EmbeddingUnavailable
from app.rag.service import RagIngestError, get_rag_service
from app.rag.storage import StorageError
from app.rag.vector_store import VectorStoreError
from app.schemas.rag import (
    RagCitation,
    RagDocumentResponse,
    RagSearchRequest,
    RagSearchResponse,
)

router = APIRouter(prefix="/rag", tags=["rag"])


def _service():
    try:
        return get_rag_service(get_settings())
    except (EmbeddingUnavailable, StorageError, VectorStoreError) as exc:
        raise ApiError("RAG_UNAVAILABLE", str(exc), status_code=503) from exc


def _to_response(document: RagDocument) -> RagDocumentResponse:
    return RagDocumentResponse(
        document_id=document.document_id,
        symbol=document.symbol,
        title=document.title,
        filename=document.filename,
        source_label=document.source_label,
        storage_backend=document.storage_backend,
        page_count=document.page_count or 0,
        chunk_count=document.chunk_count or 0,
        embedding_model=document.embedding_model,
        embedding_kind=document.embedding_kind,
        created_at=(
            document.created_at.isoformat() if document.created_at else ""
        ),
    )


@router.post(
    "/documents",
    response_model=RagDocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
    symbol: str = Form(...),
    title: str = Form(""),
    source_label: str = Form("user_upload"),
    db: Session = Depends(get_db),
) -> RagDocumentResponse:
    content = await file.read()
    service = _service()
    try:
        document = service.ingest(
            db,
            filename=file.filename or "document",
            content=content,
            symbol=symbol,
            title=title,
            source_label=source_label,
        )
    except (DocumentParseError, RagIngestError) as exc:
        raise ApiError(
            "RAG_INGEST_REJECTED", str(exc), status_code=422
        ) from exc
    except (EmbeddingUnavailable, StorageError, VectorStoreError) as exc:
        raise ApiError("RAG_UNAVAILABLE", str(exc), status_code=503) from exc
    return _to_response(document)


@router.get("/documents", response_model=list[RagDocumentResponse])
def list_documents(
    symbol: str | None = None, db: Session = Depends(get_db)
) -> list[RagDocumentResponse]:
    service = _service()
    return [_to_response(d) for d in service.list_documents(db, symbol)]


@router.delete(
    "/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
)
def delete_document(
    document_id: str, db: Session = Depends(get_db)
) -> None:
    service = _service()
    if not service.delete_document(db, document_id):
        raise ApiError(
            "RAG_DOCUMENT_NOT_FOUND",
            f"rag document not found: {document_id}",
            status_code=404,
        )


@router.post("/search", response_model=RagSearchResponse)
def search_documents(payload: RagSearchRequest) -> RagSearchResponse:
    service = _service()
    try:
        hits = service.search(
            symbol=payload.symbol, query=payload.query, top_k=payload.top_k
        )
    except (EmbeddingUnavailable, VectorStoreError) as exc:
        raise ApiError("RAG_UNAVAILABLE", str(exc), status_code=503) from exc
    return RagSearchResponse(
        symbol=payload.symbol.strip().upper(),
        query=payload.query,
        embedding_model=service.embedding.name,
        embedding_kind=service.embedding.kind,
        citations=[
            RagCitation(
                document_id=str(hit.get("document_id") or ""),
                title=str(hit.get("title") or ""),
                filename=str(hit.get("filename") or ""),
                symbol=str(hit.get("symbol") or ""),
                page=int(hit.get("page") or 1),
                chunk_index=int(hit.get("chunk_index") or 0),
                excerpt=str(hit.get("text") or ""),
                score=float(hit.get("score") or 0.0),
                source_label=str(hit.get("source_label") or ""),
                embedding_kind=str(hit.get("embedding_kind") or ""),
            )
            for hit in hits
        ],
    )
