"""Vector store: Qdrant (PRD V1.1 section 6.1), Day 12.

One client, two deployments, selected by configuration only:

- ``RAG_QDRANT_URL`` empty (default): Qdrant **local mode** --
  the real Qdrant engine embedded in-process, persisted under
  ``RAG_QDRANT_PATH`` (``:memory:`` for tests). This is what is
  verified on this machine; there is no Docker here to run the
  server.
- ``RAG_QDRANT_URL`` set (e.g. ``http://localhost:6333``): the
  same code talks to a Qdrant server. That path is
  configuration-complete but NOT verified against a live server
  in this environment; docs say so.

Collection guard: a collection is created for one embedding
dimension + model name. Opening an existing collection whose
vector size differs from the configured provider raises
``VectorStoreError`` instead of silently searching a foreign
vector space -- switching embedding providers means a new
collection (``RAG_COLLECTION``), stated in the error.
"""

from __future__ import annotations

import uuid


class VectorStoreError(RuntimeError):
    pass


class QdrantVectorStore:
    def __init__(
        self,
        *,
        url: str = "",
        path: str = "data/qdrant",
        collection: str = "finagent_rag",
        client=None,
    ) -> None:
        self.collection = collection
        self.mode = "server" if url else (
            "memory" if path == ":memory:" else "local"
        )
        if client is not None:
            self._client = client
            return
        try:
            from qdrant_client import QdrantClient
        except ImportError as exc:
            raise VectorStoreError(
                "qdrant-client is not installed; install backend "
                "requirements to enable RAG retrieval"
            ) from exc
        if url:
            self._client = QdrantClient(url=url)
        elif path == ":memory:":
            self._client = QdrantClient(location=":memory:")
        else:
            self._client = QdrantClient(path=path)

    # -- collection -------------------------------------------------
    def ensure_collection(self, dimension: int, embedding_model: str) -> None:
        from qdrant_client.models import Distance, VectorParams

        if self._client.collection_exists(self.collection):
            info = self._client.get_collection(self.collection)
            vectors = info.config.params.vectors
            size = getattr(vectors, "size", None)
            if size is not None and int(size) != dimension:
                raise VectorStoreError(
                    f"collection {self.collection!r} holds "
                    f"{size}-dim vectors but the configured "
                    f"embedding provider ({embedding_model}) "
                    f"produces {dimension}-dim vectors; point "
                    "RAG_COLLECTION at a new collection instead of "
                    "mixing vector spaces"
                )
            return
        self._client.create_collection(
            collection_name=self.collection,
            vectors_config=VectorParams(
                size=dimension, distance=Distance.COSINE
            ),
        )

    # -- writes -----------------------------------------------------
    def upsert_chunks(self, chunks: list[dict], vectors: list[list[float]]) -> None:
        from qdrant_client.models import PointStruct

        if len(chunks) != len(vectors):
            raise VectorStoreError("chunks/vectors length mismatch")
        points = [
            PointStruct(
                id=str(uuid.uuid5(
                    uuid.NAMESPACE_URL,
                    f"finagent-rag:{chunk['document_id']}:"
                    f"{chunk['chunk_index']}",
                )),
                vector=vector,
                payload=dict(chunk),
            )
            for chunk, vector in zip(chunks, vectors)
        ]
        if points:
            self._client.upsert(
                collection_name=self.collection, points=points, wait=True
            )

    def delete_document(self, document_id: str) -> None:
        from qdrant_client.models import (
            FieldCondition,
            Filter,
            FilterSelector,
            MatchValue,
        )

        if not self._client.collection_exists(self.collection):
            return
        self._client.delete(
            collection_name=self.collection,
            points_selector=FilterSelector(
                filter=Filter(must=[FieldCondition(
                    key="document_id",
                    match=MatchValue(value=document_id),
                )])
            ),
            wait=True,
        )

    # -- reads ------------------------------------------------------
    def count(self) -> int:
        if not self._client.collection_exists(self.collection):
            return 0
        return int(
            self._client.count(
                collection_name=self.collection, exact=True
            ).count
        )

    def search(
        self,
        vector: list[float],
        *,
        symbol: str | None = None,
        limit: int = 4,
        score_threshold: float | None = None,
    ) -> list[dict]:
        """Nearest chunks, optionally restricted to one symbol.

        Returns payload dicts with a ``score`` (cosine) added.
        An absent collection is an empty knowledge base, not an
        error: [] so the agent can say "no documents yet".
        """
        from qdrant_client.models import (
            FieldCondition,
            Filter,
            MatchValue,
        )

        if not self._client.collection_exists(self.collection):
            return []
        query_filter = None
        if symbol:
            query_filter = Filter(must=[FieldCondition(
                key="symbol", match=MatchValue(value=symbol)
            )])
        response = self._client.query_points(
            collection_name=self.collection,
            query=vector,
            query_filter=query_filter,
            limit=limit,
            score_threshold=score_threshold,
            with_payload=True,
        )
        hits = []
        for point in response.points:
            payload = dict(point.payload or {})
            payload["score"] = float(point.score)
            hits.append(payload)
        return hits


def get_vector_store(settings) -> QdrantVectorStore:
    return QdrantVectorStore(
        url=settings.rag_qdrant_url,
        path=settings.rag_qdrant_path,
        collection=settings.rag_collection,
    )
