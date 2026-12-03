import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"

import logging
from contextlib import asynccontextmanager

import nltk
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client.http.exceptions import ResponseHandlingException

from app.api import conversation, ingestion
from app.core.config import settings
from app.db.database import create_tables
from app.services.vector_store import reset_collection_for_privacy_migration

logger = logging.getLogger(__name__)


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
        "Two-API backend for document ingestion and conversational RAG "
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


@app.get("/", tags=["Health"])
async def root() -> dict:
    """Health check endpoint."""
    return {
        "status": "running",
        "docs": "/docs",
        "apis": ["/ingest/upload", "/chat/message"],
    }
