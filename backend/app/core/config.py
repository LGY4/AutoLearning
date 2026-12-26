from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "AutoLearning"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"
    host: str = "0.0.0.0"
    port: int = 8000
    secret_key: str = ""
    model_provider: str = "openai_compatible"
    database_url: str = "postgresql+psycopg://autolearning:autolearning@localhost:5432/autolearning"
    redis_url: str = "redis://localhost:6379/0"
    vector_store: str = "chroma"
    object_storage: str = "minio"
    repository_backend: str = "postgres"
    rag_backend: str = "chroma"
    chroma_persist_dir: str = "./data/chroma"
    chroma_collection: str = "autolearning_knowledge"
    # LLM - OpenAI-compatible API (works with DeepSeek, OpenAI, Ollama, vLLM, etc.)
    llm_api_base: str = "https://api.deepseek.com/v1"
    llm_api_key: Optional[str] = None
    llm_model: str = "deepseek-v4-pro"
    llm_max_tokens: int = 4096
    llm_temperature: float = 0.4
    llm_timeout_seconds: int = 120
    llm_cache_ttl_seconds: int = 300
    llm_cache_max_entries: int = 256
    # Optional fallback provider used once when the primary model call fails
    llm_fallback_api_base: Optional[str] = None
    llm_fallback_api_key: Optional[str] = None
    llm_fallback_model: Optional[str] = None
    # LangGraph runtime
    langgraph_max_workers: int = 4
    langgraph_timeout_seconds: int = 300
    # Embedding - local sentence-transformers (BGE-small-zh)
    embedding_provider: str = "local"
    embedding_api_url: Optional[str] = None
    embedding_api_key: Optional[str] = None
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_timeout_seconds: int = 30
    embedding_allow_fallback: bool = False
    embedding_dimension: int = 512
    # Spark (legacy, optional)
    spark_app_id: Optional[str] = None
    spark_api_key: Optional[str] = None
    spark_api_secret: Optional[str] = None
    spark_api_url: str = "wss://spark-api.xf-yun.com/x2"
    spark_model: str = "spark-x"
    spark_json_retries: int = 2
    # HuggingFace image generation
    hf_token: Optional[str] = None
    hf_endpoint: str = "https://api-inference.huggingface.co"
    # Xfyun digital human video
    xfyun_dh_app_id: str = ""
    xfyun_dh_api_key: str = ""
    xfyun_dh_api_secret: str = ""
    xfyun_dh_api_url: str = "vms.cn-huadong-1.xf-yun.com"
    xfyun_dh_persona_id: str = ""
    xfyun_dh_voice_id: str = ""
    # CORS
    cors_origins: Optional[str] = None  # comma-separated list of allowed origins

    model_config = SettingsConfigDict(
        env_file=str(_BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def model_post_init(self, __context: object) -> None:
        if not self.secret_key:
            if self.environment == "production":
                raise ValueError(
                    "SECRET_KEY must be set in production. "
                    "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
                )
            # Deterministic dev key — stable across workers, safe to lose
            import hashlib
            self.secret_key = hashlib.sha256(b"autolearning-dev-secret-key").hexdigest()

        if not self.llm_api_key:
            if self.environment == "production":
                raise ValueError("LLM_API_KEY must be set in production")

    def __repr__(self) -> str:
        def _mask(val: Optional[str]) -> str:
            if not val:
                return "***"
            return val[:4] + "***" + val[-4:] if len(val) > 12 else "***"
        return (
            f"Settings(app_name={self.app_name!r}, environment={self.environment!r}, "
            f"llm_api_key={_mask(self.llm_api_key)}, database_url=***, secret_key=***)"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
