"""Application settings (Pydantic Settings).

Single source of truth for environment configuration. All secrets come
from environment variables / .env only; this file contains no real
secret values. See backend/.env.example for placeholders.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "FinAgent"
    app_env: str = "development"
    log_level: str = "INFO"

    # CORS: only the configured frontend origin(s). Never "*".
    # Comma-separated list, e.g. "http://localhost:5173"
    frontend_origins: str = "http://localhost:5173"

    # Database / queue (placeholders come from .env.example)
    database_url: str = "mysql+pymysql://finagent:CHANGE_ME@localhost:3306/finagent"
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    # LLM (configured later, Day 4; no key is stored in code)
    llm_provider: str = "qwen"
    llm_model: str = "CHANGE_ME"
    llm_api_key: str = "CHANGE_ME"
    llm_fallback_model: str = "CHANGE_ME"

    # MCP Gateway (configured Day 2; URL/token from env only)
    mcp_provider_a_url: str = ""
    mcp_provider_a_token: str = ""
    mcp_timeout_seconds: int = 15

    # Admin (minimal, Day 2+; password hash only, never plaintext)
    admin_username: str = "admin"
    admin_password_hash: str = "CHANGE_ME"

    # RAG restricted edition (Day 12, PRD 6.1 / 8.5). Embedding:
    # local semantic model by default (DeepSeek has no embeddings
    # endpoint -- verified 2026-12-14, 404); "hashing_tfidf" is
    # the offline lexical provider for tests/demos and is
    # labelled lexical, never semantic. Qdrant: empty URL means
    # local mode persisted at rag_qdrant_path (":memory:" for
    # tests); set rag_qdrant_url for a Qdrant server. Storage:
    # local directory by default (PRD allows local first), MinIO
    # by configuration only.
    rag_embedding_provider: str = "fastembed"
    rag_embedding_model: str = "BAAI/bge-small-zh-v1.5"
    rag_embedding_cache_dir: str = ""
    rag_qdrant_url: str = ""
    rag_qdrant_path: str = "data/qdrant"
    rag_collection: str = "finagent_rag"
    rag_storage_backend: str = "local"
    rag_storage_dir: str = "data/rag_files"
    rag_minio_endpoint: str = ""
    rag_minio_bucket: str = "finagent-rag"
    rag_minio_access_key: str = ""
    rag_minio_secret_key: str = ""
    rag_minio_secure: bool = False
    rag_top_k: int = 4
    # Cosine floor for a hit to count as a citation. None means
    # "use the provider's default" (semantic and lexical scores
    # live on different scales -- see app/rag/embeddings.py).
    rag_score_threshold: float | None = None
    rag_chunk_size: int = 600
    rag_chunk_overlap: int = 80
    rag_max_upload_mb: int = 10

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.frontend_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
