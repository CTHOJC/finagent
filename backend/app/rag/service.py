"""RAG service: ingest + retrieve (Day 12, restricted edition).

Ingest: store the original file (local/MinIO boundary), extract
page text, chunk with page numbers, embed, upsert into Qdrant,
and record a ``rag_document`` row. Any failure after the file
is stored rolls the file and row back -- a half-indexed
document must not look searchable.

Retrieve: embed the query with the same provider and search
Qdrant filtered to the symbol. Hits carry the full citation
payload (document, title, page, chunk, excerpt, score, source
label) so the RAG Agent and Report can cite without another
lookup.

Source labels are part of the honesty contract:
``user_upload`` (a document the user supplied -- traceable, not
authority-verified) vs ``synthetic_fixture`` (invented demo
content, graded as mock downstream). The label is stored on
the row and in every chunk payload; nothing relabels it later.
"""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import RagDocument
from app.rag.chunking import chunk_pages, extract_pages
from app.rag.embeddings import get_embedding_provider
from app.rag.storage import get_file_store
from app.rag.vector_store import get_vector_store

SOURCE_LABELS = {"user_upload", "synthetic_fixture"}


class RagIngestError(ValueError):
    pass


class RagService:
    def __init__(self, settings, *, embedding=None, vector_store=None,
                 file_store=None) -> None:
        self.settings = settings
        self.embedding = embedding or get_embedding_provider(settings)
        self.vector_store = vector_store or get_vector_store(settings)
        self.file_store = file_store or get_file_store(settings)

    # -- ingest -----------------------------------------------------
    def ingest(
        self,
        db: Session,
        *,
        filename: str,
        content: bytes,
        symbol: str,
        title: str = "",
        source_label: str = "user_upload",
    ) -> RagDocument:
        if source_label not in SOURCE_LABELS:
            raise RagIngestError(
                f"source_label must be one of {sorted(SOURCE_LABELS)}"
            )
        symbol = symbol.strip().upper()
        if not symbol:
            raise RagIngestError("symbol is required")
        max_bytes = int(self.settings.rag_max_upload_mb) * 1024 * 1024
        if len(content) > max_bytes:
            raise RagIngestError(
                f"upload exceeds {self.settings.rag_max_upload_mb}MB limit"
            )
        if not content:
            raise RagIngestError("upload is empty")
        pages = extract_pages(filename, content)  # may raise parse error
        chunks = chunk_pages(
            pages,
            chunk_size=int(self.settings.rag_chunk_size),
            overlap=int(self.settings.rag_chunk_overlap),
        )
        if not chunks:
            raise RagIngestError("document produced no text chunks")

        document_id = str(uuid.uuid4())
        safe_name = Path(filename).name or "document"
        # Storage keys stay ASCII (object stores and filesystems
        # disagree on non-ASCII keys); the original filename is
        # kept on the document row and in chunk payloads.
        suffix = Path(safe_name).suffix.lower()
        storage_key = f"{symbol}/{document_id}/original{suffix}"
        uploaded_at = datetime.now(timezone.utc)
        document = RagDocument(
            document_id=document_id,
            symbol=symbol,
            title=title.strip() or Path(safe_name).stem,
            filename=safe_name,
            source_label=source_label,
            storage_backend=self.file_store.backend,
            storage_key=storage_key,
            page_count=len(pages),
            chunk_count=len(chunks),
            embedding_model=self.embedding.name,
            embedding_kind=self.embedding.kind,
            created_at=uploaded_at,
        )
        self.file_store.put(storage_key, content)
        try:
            self.vector_store.ensure_collection(
                self.embedding.dimension, self.embedding.name
            )
            payloads = [
                {
                    **chunk,
                    "document_id": document_id,
                    "symbol": symbol,
                    "title": document.title,
                    "filename": safe_name,
                    "source_label": source_label,
                    "uploaded_at": uploaded_at.isoformat(),
                    "embedding_model": self.embedding.name,
                    "embedding_kind": self.embedding.kind,
                }
                for chunk in chunks
            ]
            vectors = self.embedding.embed([c["text"] for c in chunks])
            self.vector_store.upsert_chunks(payloads, vectors)
            db.add(document)
            db.commit()
            db.refresh(document)
        except Exception:
            db.rollback()
            self.file_store.delete(storage_key)
            raise
        return document

    # -- retrieve ---------------------------------------------------
    def search(
        self,
        *,
        symbol: str,
        query: str,
        top_k: int | None = None,
        score_threshold: float | None = None,
    ) -> list[dict]:
        if not query.strip():
            return []
        # Dimension guard first: searching a collection built by
        # another provider must fail loudly, not return noise.
        if self.vector_store.count() == 0:
            return []
        self.vector_store.ensure_collection(
            self.embedding.dimension, self.embedding.name
        )
        vector = self.embedding.embed([query])[0]
        return self.vector_store.search(
            vector,
            symbol=symbol.strip().upper() or None,
            limit=int(top_k or self.settings.rag_top_k),
            score_threshold=(
                score_threshold
                if score_threshold is not None
                else (
                    float(self.settings.rag_score_threshold)
                    if self.settings.rag_score_threshold is not None
                    else self.embedding.default_score_threshold
                )
            ),
        )

    def document_count_for_symbol(self, db: Session, symbol: str) -> int:
        return (
            db.query(RagDocument)
            .filter(RagDocument.symbol == symbol.strip().upper())
            .count()
        )

    # -- manage -----------------------------------------------------
    def list_documents(
        self, db: Session, symbol: str | None = None
    ) -> list[RagDocument]:
        query = db.query(RagDocument)
        if symbol:
            query = query.filter(
                RagDocument.symbol == symbol.strip().upper()
            )
        return query.order_by(RagDocument.created_at.desc()).all()

    def delete_document(self, db: Session, document_id: str) -> bool:
        document = (
            db.query(RagDocument)
            .filter(RagDocument.document_id == document_id)
            .first()
        )
        if document is None:
            return False
        self.vector_store.delete_document(document_id)
        self.file_store.delete(document.storage_key)
        db.delete(document)
        db.commit()
        return True


# One service per (provider, collection, paths) per process.
# Qdrant local mode locks its on-disk directory, so constructing
# a second client for the same path in one process fails; the
# cache is also what keeps the embedding model loaded once.
# Cross-process (API + worker) sharing needs Qdrant server mode
# (RAG_QDRANT_URL) -- documented in KNOWN_ISSUES.
_cache: dict[tuple, RagService] = {}
_cache_lock = threading.Lock()


def get_rag_service(settings) -> RagService:
    key = (
        settings.rag_embedding_provider,
        settings.rag_embedding_model,
        settings.rag_qdrant_url,
        settings.rag_qdrant_path,
        settings.rag_collection,
        settings.rag_storage_backend,
        settings.rag_storage_dir,
    )
    with _cache_lock:
        service = _cache.get(key)
        if service is None:
            service = RagService(settings)
            _cache[key] = service
        return service


def clear_rag_service_cache() -> None:
    with _cache_lock:
        _cache.clear()
