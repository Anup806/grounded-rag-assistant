import uuid

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    VectorParams,
)

from app.core.config import settings

VECTOR_SIZE = 384

# Lazy-loaded singleton Qdrant client
_client: QdrantClient | None = None


def _get_client() -> QdrantClient:
    """Return a shared Qdrant client instance."""
    global _client
    if _client is None:
        _client = QdrantClient(
            url=settings.QDRANT_URL,
            api_key=settings.QDRANT_API_KEY,
        )
    return _client


def ensure_collection() -> None:
    """
    Create the Qdrant collection if it does not already exist.

    BAAI/bge-small-en-v1.5 produces 384-dimensional vectors.
    """
    client = _get_client()
    existing_names = [c.name for c in client.get_collections().collections]
    if settings.QDRANT_COLLECTION not in existing_names:
        client.create_collection(
            collection_name=settings.QDRANT_COLLECTION,
            vectors_config=VectorParams(size=VECTOR_SIZE, distance=Distance.COSINE),
        )
    # Session-scoped retrieval filters on this payload field. Qdrant Cloud
    # requires an index for keyword/UUID payload filters, including on an
    # existing collection created before session isolation was added.
    client.create_payload_index(
        collection_name=settings.QDRANT_COLLECTION,
        field_name="session_id",
        field_schema=PayloadSchemaType.KEYWORD,
        wait=True,
    )


def reset_collection_for_privacy_migration(force: bool = False) -> None:
    """Drop legacy unowned vectors before serving session-isolated retrieval."""
    client = _get_client()
    names = [c.name for c in client.get_collections().collections]
    if settings.QDRANT_COLLECTION not in names:
        ensure_collection()
        return
    if force:
        client.delete_collection(settings.QDRANT_COLLECTION)
        ensure_collection()


def store_chunks(
    chunks: list[str],
    embeddings: list[list[float]],
    document_id: int,
    filename: str,
    session_id: str,
    uploaded_at: str,
) -> int:
    """
    Upsert text chunks and their embeddings into Qdrant.

    Args:
        chunks: List of text strings (one per chunk).
        embeddings: Corresponding embedding vectors.
        document_id: SQLite document ID for traceability.
        filename: Original filename for display in search results.

    Returns:
        Number of points stored.
    """
    client = _get_client()
    ensure_collection()

    points: list[PointStruct] = [
        PointStruct(
            id=str(uuid.uuid4()),
            vector=embedding,
            payload={
                "text": chunk,
                "document_id": document_id,
                "filename": filename,
                "session_id": session_id,
                "uploaded_at": uploaded_at,
            },
        )
        for chunk, embedding in zip(chunks, embeddings)
    ]

    client.upsert(collection_name=settings.QDRANT_COLLECTION, points=points)
    return len(points)


def search_similar(
    query_embedding: list[float],
    session_id: str,
    top_k: int = 5,
) -> list[dict]:
    """
    Find the most semantically similar chunks to a query vector.

    Args:
        query_embedding: Embedding of the user's query.
        top_k: Number of top results to return.

    Returns:
        List of dicts with keys: text, score, filename.
    """
    client = _get_client()
    results = client.search(
        collection_name=settings.QDRANT_COLLECTION,
        query_vector=query_embedding,
        limit=top_k,
        query_filter=Filter(must=[FieldCondition(key="session_id", match=MatchValue(value=session_id))]),
    )
    return [
        {
            "text": hit.payload["text"],
            "score": hit.score,
            "filename": hit.payload.get("filename", "unknown"),
        }
        for hit in results
    ]


def delete_document_vectors(document_id: int) -> None:
    """Idempotently delete all chunks for a document."""
    client = _get_client()
    names = [c.name for c in client.get_collections().collections]
    if settings.QDRANT_COLLECTION not in names:
        return
    client.delete(
        collection_name=settings.QDRANT_COLLECTION,
        points_selector=Filter(must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))]),
        wait=True,
    )


def purge_legacy_vectors() -> None:
    """Legacy collection is purged by the one-time startup migration."""
    return None
