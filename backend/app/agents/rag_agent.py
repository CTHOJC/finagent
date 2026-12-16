"""RAG Agent node (PRD V1.1 section 8.5, Day 12 P1 restricted).

Retrieves announcement / financial-report chunks for the symbol
from the local knowledge base (Qdrant) and returns them as
cited excerpts. Design choices, all in service of the existing
honesty contract:

- No LLM call. Observations are verbatim excerpts with their
  citation (title, page); the agent cannot paraphrase a figure
  into existence, and per-task LLM cost is unchanged.
- Every number inside an excerpt is extracted into
  ``data.cited_numbers`` so the deterministic Reviewer grounds
  quoted numbers against the citation itself (PRD 9.1). A
  number that somehow fails grounding gets its excerpt dropped
  from the report by the usual downgrade path.
- ``unavailable`` -- never a fabricated summary -- when no
  document is indexed for the symbol, no chunk clears the
  score threshold, or the embedding provider cannot run here
  (e.g. semantic model weights not downloaded). The reason is
  stated in the summary and warnings.
- Source labels survive: synthetic-fixture citations are
  labelled 合成夹具 in the observation text and graded as mock
  evidence downstream; user uploads are traceable but not
  authority-verified.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.agents.outputs import RagAnalysis
from app.agents.reviewer import extract_numbers
from app.agents.state import FinAgentState
from app.core.config import get_settings

# Retrieval query: the vocabulary announcements actually use.
# A lexical provider needs wording overlap (measured Day 12:
# a synonym-only query scored 0.012 vs 0.21+ for the document's
# own wording); the semantic provider is less sensitive, but
# concrete terms help both.
_QUERY_TERMS = (
    "公告 财务报告 营业收入 净利润 现金红利 风险提示 "
    "重大事项 业绩 增长"
)


def _unavailable(symbol: str, code: str, message: str) -> RagAnalysis:
    summary = f"{symbol} 公告/财报知识库暂不可用：{message}"
    return RagAnalysis(
        symbol=symbol,
        status="unavailable",
        data_mode="unknown",
        summary=summary,
        warnings=[summary],
        error=code,
    )


def rag_node(state: FinAgentState, *, rag_service=None) -> dict:
    """LangGraph node: cited chunks -> structured RagAnalysis."""
    if "rag" not in (state.get("modules") or []):
        return {}
    task_id = state["task_id"]
    symbol = state["symbol"]
    settings = get_settings()
    try:
        if rag_service is None:
            from app.rag.service import get_rag_service

            rag_service = get_rag_service(settings)
        hits = rag_service.search(
            symbol=symbol, query=f"{symbol} {_QUERY_TERMS}"
        )
    except Exception as exc:
        # Embedding model missing, Qdrant path locked, dimension
        # mismatch: retrieval did not run, so say so. This is a
        # recorded unavailable, not a silent empty success.
        analysis = _unavailable(
            symbol, "rag_unavailable", f"检索未运行（{exc}）"
        )
        return {
            "rag_result": analysis.model_dump(),
            "warnings": list(analysis.warnings),
        }

    if not hits:
        analysis = _unavailable(
            symbol,
            "no_documents",
            "该股票尚无已索引的公告/财报文档，或无片段达到"
            "引用分数阈值；请先在工作台上传文档",
        )
        return {
            "rag_result": analysis.model_dump(),
            "warnings": list(analysis.warnings),
        }

    retrieved_at = datetime.now(timezone.utc).isoformat()
    citations: list[dict] = []
    observations: list[str] = []
    evidence: list[dict] = []
    cited_numbers: list[float] = []
    labels: set[str] = set()
    for hit in hits:
        label = str(hit.get("source_label") or "user_upload")
        labels.add(label)
        excerpt = str(hit.get("text") or "")
        citation = {
            "document_id": str(hit.get("document_id") or ""),
            "title": str(hit.get("title") or ""),
            "filename": str(hit.get("filename") or ""),
            "page": int(hit.get("page") or 1),
            "chunk_index": int(hit.get("chunk_index") or 0),
            "excerpt": excerpt,
            "score": float(hit.get("score") or 0.0),
            "source_label": label,
            "embedding_model": str(hit.get("embedding_model") or ""),
            "embedding_kind": str(hit.get("embedding_kind") or ""),
            "uploaded_at": hit.get("uploaded_at"),
        }
        citations.append(citation)
        label_text = (
            "合成夹具，非真实公告" if label == "synthetic_fixture"
            else "用户上传文档"
        )
        observations.append(
            f"引用《{citation['title']}》第{citation['page']}页"
            f"（{label_text}）：{excerpt}"
        )
        cited_numbers.extend(
            n["value"] for n in extract_numbers(excerpt)
        )
        evidence.append(
            {
                "source": citation["title"] or citation["filename"],
                "reference": (
                    f"rag:{citation['document_id']}"
                    f"#p{citation['page']}"
                ),
                "data_timestamp": hit.get("uploaded_at"),
                "retrieved_at": retrieved_at,
                # Synthetic content grades as mock (C); a user
                # upload is traceable but not authority-verified
                # (B at best, per reviewer.grade_evidence).
                "data_mode": (
                    "mock" if label == "synthetic_fixture"
                    else "user_upload"
                ),
            }
        )

    data_mode = (
        "synthetic_fixture" if labels == {"synthetic_fixture"}
        else "user_upload"
    )
    warnings: list[str] = []
    if "synthetic_fixture" in labels:
        warnings.append(
            "引用包含合成夹具文档（非真实公告），数字仅用于"
            "演示检索与引用链路"
        )
    if rag_service.embedding.kind == "lexical":
        warnings.append(
            "本次检索使用词法向量（hashing TF-IDF，非语义检索）；"
            "同义改写的召回弱于语义模型"
        )
    analysis = RagAnalysis(
        symbol=symbol,
        status="success",
        data_mode=data_mode,
        source=f"rag:{rag_service.embedding.name}",
        data_timestamp=max(
            (str(c["uploaded_at"]) for c in citations if c["uploaded_at"]),
            default=None,
        ),
        retrieved_at=retrieved_at,
        summary=(
            f"{symbol} 已从公告/财报知识库检索到相关片段，"
            "引用出处与原文见报告新闻与公告章节。"
        ),
        observations=observations,
        warnings=warnings,
        data={
            "citations": citations,
            "cited_numbers": cited_numbers,
            "evidence": evidence,
            "embedding_model": rag_service.embedding.name,
            "embedding_kind": rag_service.embedding.kind,
            "retrieval": "qdrant",
        },
    )
    agent_result = analysis.to_agent_result(task_id)
    return {
        "rag_result": analysis.model_dump(),
        "evidence": agent_result.evidence,
        "warnings": warnings,
    }
