"""Test isolation: the suite must never depend on ambient credentials.

Once backend/.env holds a real key, get_settings() would report live
mode and graph tests would attempt real LLM calls. Force mock-mode
LLM settings for every test and clear the cached Settings so each
test reads the mocked environment, not the developer's .env.

Day 12: same for RAG -- force the offline lexical embedding
provider (no model download in tests, ever) and point Qdrant /
file storage at a per-test tmp directory, so the suite never
touches the developer's data/ directory or a real collection.
The lexical provider is labelled lexical in results; tests
that assert citation behaviour are testing retrieval plumbing,
not semantic quality.
"""

import pytest

from app.core.config import get_settings
from app.rag.service import clear_rag_service_cache


@pytest.fixture(autouse=True)
def _force_llm_mock_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_PROVIDER", "qwen")
    monkeypatch.setenv("LLM_MODEL", "CHANGE_ME")
    monkeypatch.setenv("LLM_API_KEY", "CHANGE_ME")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "CHANGE_ME")
    monkeypatch.setenv("RAG_EMBEDDING_PROVIDER", "hashing_tfidf")
    monkeypatch.setenv("RAG_QDRANT_URL", "")
    monkeypatch.setenv("RAG_QDRANT_PATH", str(tmp_path / "qdrant"))
    monkeypatch.setenv("RAG_STORAGE_BACKEND", "local")
    monkeypatch.setenv("RAG_STORAGE_DIR", str(tmp_path / "rag_files"))
    get_settings.cache_clear()
    clear_rag_service_cache()
    yield
    get_settings.cache_clear()
    clear_rag_service_cache()
