from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings


BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    GROQ_API_KEY: str
    QDRANT_URL: str = "http://localhost:6333"
    QDRANT_API_KEY: str | None = None
    QDRANT_COLLECTION: str = "backend_rag_docs"
    ADMIN_API_KEY: str | None = None
    LOG_SESSION_IDS: bool = False
    ENVIRONMENT: str = "production"
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:3000"
    REDIS_URL: str = "redis://localhost:6379"
    DATABASE_URL: str = Field(
        default=f"sqlite:///{(BACKEND_DIR / 'rag_backend.db').as_posix()}",
        validation_alias=AliasChoices("DATABASE_URL", "SQLITE_URL"),
    )
    GROQ_GUARD_MODEL: str = "meta-llama/llama-prompt-guard-2-86m"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    GROQ_MODEL: str = "openai/gpt-oss-20b"
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 50
    TOP_K: int = 5
    UPLOAD_DIR: str = str(REPO_ROOT / "uploads")

    class Config:
        env_file = str(REPO_ROOT / ".env")
        extra = "ignore"


settings = Settings()
