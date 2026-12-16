from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"

    # PostgreSQL + pgvector
    DATABASE_URL: str = "postgresql+asyncpg://supportpilot:supportpilot@localhost:5432/supportpilot"
    POSTGRES_USER: str = "supportpilot"
    POSTGRES_PASSWORD: str = "supportpilot"
    POSTGRES_DB: str = "supportpilot"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"
    INGESTION_QUEUE_KEY: str = "supportpilot:ingestion_queue"

    # Auth / JWT
    JWT_SECRET_KEY: str = "change-me-in-production-min-32-chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Storage & Embeddings
    UPLOAD_DIR: str = "./data/uploads"
    EMBEDDING_MODEL_ID: str = "BAAI/bge-small-en-v1.5"
    RAG_SIMILARITY_THRESHOLD: float = 0.38
    RAG_TOP_K: int = 5
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 80

    # LLM Provider ("hf" | "openai" | "gemini")
    LLM_PROVIDER: str = "hf"
    HF_MODEL_ID: str = "Qwen/Qwen2.5-0.5B-Instruct"
    HF_DEVICE: str = "auto"
    HF_MAX_NEW_TOKENS: int = 256
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.0-flash"

    # Evaluation NLI Model
    NLI_MODEL_ID: str = "cross-encoder/nli-deberta-v3-small"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
