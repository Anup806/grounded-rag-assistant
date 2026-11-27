from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastembed import TextEmbedding

_MODEL_NAME = "BAAI/bge-small-en-v1.5"
_CACHE_DIR = "./.fastembed_cache"

# Lazy-loaded singleton — model files are downloaded and loaded on first use.
_model: TextEmbedding | None = None


def _get_model() -> TextEmbedding:
    """Load the FastEmbed model once and reuse it for the process lifetime."""
    global _model
    if _model is None:
        from fastembed import TextEmbedding

        _model = TextEmbedding(_MODEL_NAME, cache_dir=_CACHE_DIR)
    return _model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """
    Generate embeddings for a batch of text strings.

    Args:
        texts: List of strings to embed.

    Returns:
        List of embedding vectors (each a list of floats).
    """
    return [embedding.tolist() for embedding in _get_model().embed(texts)]


def embed_query(query: str) -> list[float]:
    """
    Generate an embedding for a single query string.

    Args:
        query: The user's search query.

    Returns:
        Embedding vector as a list of floats.
    """
    return embed_texts([query])[0]
