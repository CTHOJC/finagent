"""Embedding providers for the restricted RAG edition (Day 12).

Two providers, chosen only by configuration and always labelled
for what they are:

- ``fastembed``: a real local semantic model (default
  ``BAAI/bge-small-zh-v1.5``, ONNX via fastembed). This is the
  production default. The model weights download on first use;
  on a machine where that download has not happened (or is not
  approved / has no disk for it) constructing the provider
  raises ``EmbeddingUnavailable`` and the RAG Agent reports
  ``unavailable`` -- it never silently falls back to a weaker
  vector space, because mixing vector spaces in one collection
  would corrupt retrieval.
- ``hashing_tfidf``: a pure-stdlib lexical vectorizer (character
  n-gram feature hashing with sublinear term frequency, the
  same family as sklearn's HashingVectorizer). It is REAL
  lexical retrieval -- keyword overlap, not semantics -- and is
  labelled as such everywhere it surfaces. It exists so tests
  and offline demos run deterministically with no download;
  it must never be described as semantic search.

Why not an API? The configured LLM provider (DeepSeek) has no
embeddings endpoint -- verified 2026-12-14, POST /v1/embeddings
returns 404. Qwen/DashScope does offer embeddings, but no Qwen
key is configured in this project, so a local model is the
honest default.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol


class EmbeddingUnavailable(RuntimeError):
    """The configured embedding provider cannot run here."""


class EmbeddingProvider(Protocol):
    name: str  # e.g. "fastembed:BAAI/bge-small-zh-v1.5"
    kind: str  # "semantic" | "lexical"
    dimension: int
    default_score_threshold: float

    def embed(self, texts: list[str]) -> list[list[float]]:
        ...


class FastEmbedProvider:
    """Local semantic embeddings via fastembed (ONNX runtime).

    Construction loads (and on first use downloads) the model;
    any failure raises EmbeddingUnavailable with the reason, so
    callers degrade honestly instead of pretending retrieval ran.
    """

    kind = "semantic"
    # Cosine floor for a citation-grade hit with BGE vectors.
    default_score_threshold = 0.35

    def __init__(self, model_name: str, cache_dir: str = "") -> None:
        self.name = f"fastembed:{model_name}"
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:
            raise EmbeddingUnavailable(
                "fastembed is not installed; install backend "
                "requirements or set RAG_EMBEDDING_PROVIDER="
                "hashing_tfidf for offline lexical retrieval"
            ) from exc
        try:
            kwargs = {"cache_dir": cache_dir} if cache_dir else {}
            self._model = TextEmbedding(model_name=model_name, **kwargs)
            probe = list(self._model.embed(["维度探针"]))
        except Exception as exc:
            raise EmbeddingUnavailable(
                f"embedding model {model_name} could not be loaded "
                f"({type(exc).__name__}: {exc}); first use downloads "
                "the weights (~100MB) and needs network + disk"
            ) from exc
        self.dimension = len(probe[0])

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in vec] for vec in self._model.embed(texts)]


# CJK characters and alphanumeric runs are the token alphabet;
# punctuation / whitespace only separate.
_TOKEN_CHARS = re.compile(r"[0-9a-zA-Z\u4e00-\u9fff]+")


def _char_ngrams(text: str) -> list[tuple[str, float]]:
    """(gram, weight): unigrams at half weight (they rescue
    recall when wording differs, e.g. 分红 vs 现金红利）, bi- and
    trigrams at full weight for phrase precision."""
    grams: list[tuple[str, float]] = []
    for run in _TOKEN_CHARS.findall(text.lower()):
        for n, weight in ((1, 0.5), (2, 1.0), (3, 1.0)):
            for i in range(len(run) - n + 1):
                grams.append((run[i:i + n], weight))
    return grams


class HashingTfidfProvider:
    """Lexical feature-hashing vectorizer (stdlib only).

    Character 2/3-grams hashed into ``dimension`` buckets with
    sublinear TF (1 + log count) and L2 normalisation. There is
    no corpus IDF (hashing vectorizers are stateless by design),
    so common grams are not down-weighted -- retrieval quality
    is keyword-overlap grade, and ``kind`` says "lexical" so no
    report or doc can mistake it for semantic search.
    """

    kind = "lexical"
    # Lexical hashing cosines run far lower than semantic ones;
    # measured on the synthetic fixture, related queries score
    # ~0.1-0.3 and unrelated ones ~0.
    default_score_threshold = 0.05

    def __init__(self, dimension: int = 1024) -> None:
        self.dimension = dimension
        self.name = f"hashing_tfidf:char-ngram-{dimension}"

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            counts: dict[int, float] = {}
            for gram, weight in _char_ngrams(text):
                digest = hashlib.md5(gram.encode("utf-8")).digest()
                bucket = int.from_bytes(digest[:4], "little") % self.dimension
                # Signed hashing (like sklearn's alternate_sign)
                # keeps collisions from systematically inflating
                # similarity.
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                counts[bucket] = counts.get(bucket, 0.0) + sign * weight
            vec = [0.0] * self.dimension
            for bucket, count in counts.items():
                if count:
                    vec[bucket] = math.copysign(
                        1.0 + math.log(abs(count)), count
                    )
            norm = math.sqrt(sum(v * v for v in vec))
            if norm > 0:
                vec = [v / norm for v in vec]
            vectors.append(vec)
        return vectors


def get_embedding_provider(settings) -> EmbeddingProvider:
    """Build the configured provider or raise EmbeddingUnavailable."""
    provider = str(settings.rag_embedding_provider or "").strip().lower()
    if provider == "fastembed":
        return FastEmbedProvider(
            settings.rag_embedding_model,
            cache_dir=settings.rag_embedding_cache_dir,
        )
    if provider in ("hashing_tfidf", "hashing", "tfidf"):
        return HashingTfidfProvider()
    raise EmbeddingUnavailable(
        f"unknown RAG_EMBEDDING_PROVIDER {provider!r}; "
        "expected 'fastembed' or 'hashing_tfidf'"
    )
