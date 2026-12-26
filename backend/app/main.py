import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"

import logging
import uuid
import redis
from contextlib import asynccontextmanager

import nltk
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client.http.exceptions import ResponseHandlingException

from app.api import admin, conversation, ingestion
from app.core.config import settings
from app.db.database import create_tables
from app.services.vector_store import reset_collection_for_privacy_migration

logger = logging.getLogger(__name__)
_session_redis = redis.from_url(settings.REDIS_URL, decode_responses=True)


def log_session_created(session_id: str) -> None:
    if settings.ENVIRONMENT == "development" or settings.LOG_SESSION_IDS:
        logger.info("Anonymous session created: %s", session_id)
    else:
        logger.info("Anonymous session created: [redacted]")


def _ensure_nltk_tokenizers() -> None:
    """Download missing sentence tokenizer data when the service starts."""
    for package, resource in (
        ("punkt", "tokenizers/punkt"),
        ("punkt_tab", "tokenizers/punkt_tab"),
    ):
        try:
            nltk.data.find(resource)
        except LookupError:
            try:
                if not nltk.download(package, quiet=True):
                    logger.warning("Could not download NLTK resource %s", package)
            except Exception:
                logger.exception("Could not download NLTK resource %s", package)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Run startup tasks before the server begins accepting requests:
    - Ensure NLTK sentence tokenizer resources are available
    - Create database tables (idempotent)
    - Ensure Qdrant collection exists (idempotent)
    """
    _ensure_nltk_tokenizers()
    legacy_documents = create_tables()
    try:
        reset_collection_for_privacy_migration(force=legacy_documents)
    except ResponseHandlingException as exc:
        logger.warning("Skipping Qdrant collection initialization during startup: %s", exc)
    yield
    # No teardown needed


app = FastAPI(
    title="Backend RAG",
    description=(
        "Backend for document ingestion, conversational RAG, and protected administration "
        "with Redis-backed multi-turn memory and LLM-powered appointment booking."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in settings.CORS_ORIGINS.split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ingestion.router)
app.include_router(conversation.router)
app.include_router(admin.router)


@app.post("/session", tags=["Anonymous Session"])
async def create_anonymous_session(idempotency_key: str = Header(..., alias="Idempotency-Key")) -> dict:
    """Create a bearer capability for an anonymous browser conversation."""
    try:
        key_uuid = uuid.UUID(idempotency_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid session initialization key.") from exc
    if key_uuid.version != 4 or str(key_uuid) != idempotency_key.lower():
        raise HTTPException(status_code=400, detail="Invalid session initialization key.")
    redis_key = f"session_init:{key_uuid}"
    session_id = _session_redis.get(redis_key)
    created = False
    if not session_id:
        candidate = str(uuid.uuid4())
        created = _session_redis.set(redis_key, candidate, nx=True, ex=86_400)
        session_id = candidate if created else _session_redis.get(redis_key)
    if created:
        log_session_created(session_id)
    return {"session_id": session_id}


@app.get("/", tags=["Health"])
async def root() -> dict:
    """Health check endpoint."""
    return {
        "status": "running",
        "docs": "/docs",
        "apis": ["/session", "/ingest/upload", "/chat/message", "/admin"],
    }
