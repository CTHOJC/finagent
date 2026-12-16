"""Day 12 RAG restricted edition tests.

What these prove, and what they do not:

- Ingest -> chunk (page numbers) -> embed -> Qdrant local mode
  -> search -> cited excerpt works end to end on this machine.
- The embedding provider in tests is the lexical hashing
  provider (conftest forces it): retrieval plumbing and
  citation honesty are proven, semantic quality is NOT -- the
  semantic model (fastembed BGE) needs a weights download that
  has not been approved/run here, and no test may trigger it.
- Synthetic-fixture content stays labelled synthetic through
  ingest, retrieval, the agent, the Reviewer and the report;
  excerpt numbers ground against data.cited_numbers, and an
  ungrounded excerpt is downgraded out of the report.
- MinIO storage is exercised only through a fake client; a
  live MinIO server remains unverified (no Docker here).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.agents.graph import run_single_stock
from app.agents.report import build_report
from app.agents.reviewer import review_agent_results
from app.agents.state import initial_state
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.main import app
from app.mcp.gateway import Gateway
from app.mcp.providers import MockProvider
from app.models import Base
from app.rag.chunking import DocumentParseError, chunk_pages, extract_pages
from app.rag.embeddings import (
    EmbeddingUnavailable,
    HashingTfidfProvider,
    get_embedding_provider,
)
from app.rag.service import RagService
from app.rag.storage import MinioFileStore
from app.rag.vector_store import QdrantVectorStore, VectorStoreError

ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(
    bind=ENGINE, autoflush=False, autocommit=False
)

SYNTHETIC_DOC = (
    "合成夹具，非真实公告。示例公司年度报告摘要："
    "营业收入为123.45亿元，同比增长8.6%。"
    "归属于上市公司股东的净利润为45.67亿元。"
    "公司拟每10股派发现金红利12.00元。"
    "风险提示：原材料价格波动可能影响毛利率。"
)


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(
        rag_embedding_provider="hashing_tfidf",
        rag_qdrant_path=str(tmp_path / "qdrant"),
        rag_storage_dir=str(tmp_path / "files"),
    )
    values.update(overrides)
    return Settings(**values)


def _db():
    Base.metadata.drop_all(ENGINE)
    Base.metadata.create_all(ENGINE)
    return TestingSessionLocal()


def _service_with_doc(tmp_path) -> tuple[RagService, object]:
    db = _db()
    service = RagService(_settings(tmp_path))
    document = service.ingest(
        db,
        filename="合成年报摘要.md",
        content=SYNTHETIC_DOC.encode("utf-8"),
        symbol="600519.SH",
        title="合成夹具年报摘要",
        source_label="synthetic_fixture",
    )
    return service, document


def _minimal_pdf(text: str) -> bytes:
    """A one-page PDF with extractable ASCII text (test fixture)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
        + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


# -- chunking / extraction -------------------------------------------

def test_chunk_pages_keeps_page_numbers_and_overlap():
    pages = [
        (1, "第一页第一句。第一页第二句，内容稍长一些用于切分。"),
        (2, "第二页第一句。第二页第二句。"),
    ]
    chunks = chunk_pages(pages, chunk_size=30, overlap=10)
    assert chunks
    assert chunks[0]["page"] == 1
    assert any(c["page"] == 2 for c in chunks)
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_extract_pdf_pages_and_reject_garbage():
    pages = extract_pages("report.pdf", _minimal_pdf("Revenue 123.45"))
    assert pages[0][0] == 1
    assert "Revenue" in pages[0][1]
    with pytest.raises(DocumentParseError):
        extract_pages("report.pdf", b"not a pdf at all")
    with pytest.raises(DocumentParseError):
        extract_pages("report.docx", b"whatever")


# -- embedding honesty ------------------------------------------------

def test_hashing_provider_is_lexical_and_ranks_related_first():
    provider = HashingTfidfProvider()
    assert provider.kind == "lexical"
    docs = [
        "营业收入与净利润同比增长",
        "台风登陆沿海带来强降雨",
    ]
    query, related, unrelated = provider.embed(
        ["营业收入和净利润", *docs]
    )

    def cos(a, b):
        return sum(x * y for x, y in zip(a, b))

    assert cos(query, related) > cos(query, unrelated)


def test_unknown_embedding_provider_fails_loudly(tmp_path):
    with pytest.raises(EmbeddingUnavailable):
        get_embedding_provider(_settings(tmp_path,
                                         rag_embedding_provider="nope"))


# -- service ingest / search / delete ---------------------------------

def test_ingest_search_delete_roundtrip(tmp_path):
    service, document = _service_with_doc(tmp_path)
    assert document.chunk_count >= 1
    assert document.embedding_kind == "lexical"
    assert document.source_label == "synthetic_fixture"

    hits = service.search(
        symbol="600519.SH", query="营业收入 净利润 现金红利"
    )
    assert hits, "related query must retrieve the fixture chunk"
    hit = hits[0]
    assert hit["document_id"] == document.document_id
    assert hit["page"] == 1
    assert "123.45" in hit["text"]
    assert hit["source_label"] == "synthetic_fixture"

    # Symbol filter: another symbol sees nothing.
    assert service.search(symbol="000001.SZ", query="营业收入") == []

    db = TestingSessionLocal()
    assert service.delete_document(db, document.document_id) is True
    assert service.search(symbol="600519.SH", query="营业收入") == []
    assert service.delete_document(db, document.document_id) is False


def test_dimension_mismatch_is_a_loud_error(tmp_path):
    service, _ = _service_with_doc(tmp_path)
    # Same store, wrong dimension: opening the existing
    # collection for another provider must fail loudly instead
    # of searching a foreign vector space. (A second Qdrant
    # local client on the same path is itself refused by the
    # engine's file lock -- the cross-process limitation
    # documented in KNOWN_ISSUES.)
    with pytest.raises(VectorStoreError, match="mixing vector spaces"):
        service.vector_store.ensure_collection(
            512, "fastembed:BAAI/bge-small-zh-v1.5"
        )
    assert service.vector_store.count() >= 1


def test_minio_store_through_fake_client():
    class FakeMinio:
        def __init__(self):
            self.objects = {}
            self.bucket = None

        def bucket_exists(self, bucket):
            return self.bucket == bucket

        def make_bucket(self, bucket):
            self.bucket = bucket

        def put_object(self, bucket, key, data, length):
            self.objects[(bucket, key)] = data.read()

        def get_object(self, bucket, key):
            import io

            class Resp(io.BytesIO):
                def close(self):
                    pass

                def release_conn(self):
                    pass

            return Resp(self.objects[(bucket, key)])

        def remove_object(self, bucket, key):
            self.objects.pop((bucket, key), None)

    store = MinioFileStore(
        "localhost:9000", "finagent-rag", "ak", "sk", client=FakeMinio()
    )
    store.put("600519.SH/doc/original.pdf", b"%PDF-fake")
    assert store.get("600519.SH/doc/original.pdf") == b"%PDF-fake"
    store.delete("600519.SH/doc/original.pdf")


# -- agent + reviewer + report -----------------------------------------

def test_graph_rag_citations_grounded_and_labelled(tmp_path):
    service, _ = _service_with_doc(tmp_path)
    state = run_single_stock(
        "task-rag-1",
        "600519.SH",
        modules=["market", "financial", "news", "rag"],
        gateway=Gateway(providers=[MockProvider()]),
        rag_service=service,
    )
    rag = state["rag_result"]
    assert rag["status"] == "success"
    assert rag["data"]["citations"]
    assert state["merge_result"]["statuses"]["rag"] == "success"
    # Market data is still Mock; RAG provenance does not blur it.
    assert state["data_mode"] == "mock"

    review = state["review_result"]
    # Excerpt numbers (123.45亿元 etc.) were checked and grounded
    # against the citation itself -- the first time the Reviewer
    # has real numbers to check in Mock mode.
    assert review["checked_numbers"] > 0
    assert review["ungrounded"] == []

    report = state["report"]
    section5 = report["sections"][4]["content"]
    assert "合成夹具年报摘要" in section5
    assert "合成夹具，非真实公告" in section5
    assert "123.45" in section5
    assert any(
        str(e.get("reference") or "").startswith("rag:")
        for e in report["evidence"]
    )


def test_graph_rag_unavailable_without_documents(tmp_path):
    db = _db()
    service = RagService(_settings(tmp_path))
    assert service.list_documents(db) == []
    state = run_single_stock(
        "task-rag-2",
        "600519.SH",
        modules=["market", "rag"],
        gateway=Gateway(providers=[MockProvider()]),
        rag_service=service,
    )
    assert state["rag_result"]["status"] == "unavailable"
    assert state["merge_result"]["statuses"]["rag"] == "unavailable"
    section5 = state["report"]["sections"][4]
    assert section5["available"] is False
    assert "知识库" in (section5["unavailable_reason"] or "")


def test_ungrounded_excerpt_is_downgraded_out_of_report():
    """If an excerpt number cannot ground, the excerpt leaves
    the report body (PRD 9.1) -- citation or not."""
    state = initial_state(
        "task-rag-3", "600519.SH", modules=["market", "news", "rag"]
    )
    excerpt = "营业收入为999.99亿元。"
    state["rag_result"] = {
        "symbol": "600519.SH",
        "status": "success",
        "data_mode": "user_upload",
        "source": "rag:test",
        "summary": "已检索到相关片段。",
        "observations": [f"引用《某公告》第1页（用户上传文档）：{excerpt}"],
        "warnings": [],
        "error": None,
        "data": {
            "citations": [{
                "document_id": "doc-1", "title": "某公告",
                "filename": "a.pdf", "page": 1, "chunk_index": 0,
                "excerpt": excerpt, "score": 0.9,
                "source_label": "user_upload",
                "embedding_model": "test", "embedding_kind": "lexical",
                "uploaded_at": "2026-12-14T00:00:00+00:00",
            }],
            # Deliberately empty: the number has no evidence.
            "cited_numbers": [],
            "evidence": [{
                "source": "某公告", "reference": "rag:doc-1#p1",
                "data_timestamp": "2026-12-14T00:00:00+00:00",
                "retrieved_at": "2026-12-14T00:00:00+00:00",
                "data_mode": "user_upload",
            }],
        },
    }
    state["merge_result"] = {
        "statuses": {"market": "skipped", "financial": "skipped",
                     "news": "unavailable", "rag": "success"},
        "data_mode": "unknown",
    }
    state["evidence"] = state["rag_result"]["data"]["evidence"]
    review = review_agent_results({"rag": state["rag_result"]})
    assert review["ungrounded"], "999.99 must not ground"
    state["review_result"] = review
    report = build_report(state)
    section5 = report["sections"][4]["content"]
    assert "999.99" not in section5
    assert "已降级" in section5


# -- API ----------------------------------------------------------------

@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    Base.metadata.drop_all(ENGINE)
    Base.metadata.create_all(ENGINE)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides[get_db] = _override_get_db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)
    for route in app.routes:
        sub = getattr(route, "app", None)
        if sub is not None and hasattr(sub, "dependency_overrides"):
            sub.dependency_overrides.pop(get_db, None)


def test_rag_api_upload_search_list_delete(api_client):
    resp = api_client.post(
        "/api/v1/rag/documents",
        files={"file": ("合成年报摘要.md", SYNTHETIC_DOC.encode(),
                        "text/markdown")},
        data={"symbol": "600519.SH", "title": "合成夹具年报摘要",
              "source_label": "synthetic_fixture"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_label"] == "synthetic_fixture"
    assert body["embedding_kind"] == "lexical"
    document_id = body["document_id"]

    listed = api_client.get(
        "/api/v1/rag/documents", params={"symbol": "600519.SH"}
    )
    assert [d["document_id"] for d in listed.json()] == [document_id]

    search = api_client.post(
        "/api/v1/rag/search",
        json={"symbol": "600519.SH", "query": "营业收入 净利润"},
    )
    assert search.status_code == 200, search.text
    citations = search.json()["citations"]
    assert citations and "123.45" in citations[0]["excerpt"]
    assert search.json()["embedding_kind"] == "lexical"

    deleted = api_client.delete(f"/api/v1/rag/documents/{document_id}")
    assert deleted.status_code == 204
    again = api_client.delete(f"/api/v1/rag/documents/{document_id}")
    assert again.status_code == 404


def test_rag_api_rejects_unparseable_upload(api_client):
    resp = api_client.post(
        "/api/v1/rag/documents",
        files={"file": ("broken.pdf", b"not a pdf", "application/pdf")},
        data={"symbol": "600519.SH"},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "RAG_INGEST_REJECTED"
