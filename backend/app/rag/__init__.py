"""RAG restricted edition (PRD V1.1 P1, Day 12).

Announcement / financial-report upload, chunking, vector
retrieval and cited excerpts. Qdrant for vectors (local mode
by default, server by configuration), local/MinIO file
storage, local semantic embedding by default with an honestly
labelled lexical provider for offline use. See
``app/rag/embeddings.py`` for why there is no embedding API
call, and ``docs/KNOWN_ISSUES.md`` for what is and is not
verified on this machine.
"""

from app.rag.service import RagService, get_rag_service

__all__ = ["RagService", "get_rag_service"]
