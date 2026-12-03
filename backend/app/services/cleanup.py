"""Retryable document retention cleanup. Run with `python -m app.services.cleanup`."""
from datetime import datetime, timedelta, timezone

from app.db.database import SessionLocal
from app.db.models import Document
from app.services.vector_store import delete_document_vectors, purge_legacy_vectors


def cleanup_expired_documents(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=24)
    # Legacy metadata has no trustworthy ownership. Purge its vectors and metadata.
    purge_legacy_vectors()
    db = SessionLocal()
    try:
        expired = db.query(Document).filter(Document.uploaded_at <= cutoff).all()
        removed = 0
        for document in expired:
            # If Qdrant deletion fails, metadata remains and the next run retries.
            delete_document_vectors(document.id)
            db.delete(document)
            db.commit()
            removed += 1
        return removed
    finally:
        db.close()


if __name__ == "__main__":
    cleanup_expired_documents()
