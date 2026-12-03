from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import conversation, ingestion
from app.db.database import get_db
from app.db.models import Base, Booking, Document
from app.main import app
from app.services import cleanup, rag


def _client(db_session):
    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    return TestClient(app)


def _database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_rag_passes_session_to_retriever(monkeypatch):
    seen = {}
    monkeypatch.setattr(rag, "embed_query", lambda _: [0.0])
    monkeypatch.setattr(rag, "search_similar", lambda **kw: seen.update(kw) or [])
    monkeypatch.setattr(rag, "get_chat_history", lambda _: [])
    class Reply:
        choices = [type("Choice", (), {"message": type("Message", (), {"content": "No documents found. Please verify the facts before use"})()})()]
    class Client:
        class chat:
            class completions:
                @staticmethod
                def create(**_): return Reply()
    monkeypatch.setattr(rag, "_get_groq", lambda: Client())
    rag.generate_rag_response("same query", "session-a")
    assert seen["session_id"] == "session-a"


def test_session_booking_is_scoped_and_admin_requires_secret(monkeypatch):
    db = _database()
    db.add_all([
        Booking(session_id="session-a", name="A", email="a@x", date="tomorrow", time="9"),
        Booking(session_id="session-b", name="B", email="b@x", date="tomorrow", time="10"),
    ])
    db.commit()
    monkeypatch.setattr(conversation.settings, "ADMIN_API_KEY", "test-secret")
    client = _client(db)
    own = client.get("/chat/bookings/session-a")
    assert own.status_code == 200 and own.json()["booking"]["name"] == "A"
    assert client.get("/chat/bookings").status_code == 401
    assert client.get("/chat/bookings", headers={"X-Admin-API-Key": "wrong"}).status_code == 401
    assert client.get("/chat/bookings", headers={"X-Admin-API-Key": "test-secret"}).json()["total"] == 2
    assert client.delete("/chat/bookings", headers={"X-Admin-API-Key": "test-secret"}).json()["deleted_count"] == 2


def test_cleanup_deletes_only_expired_and_retries(monkeypatch):
    db = _database()
    now = datetime.now(timezone.utc)
    db.add_all([
        Document(filename="old", file_type="txt", chunk_strategy="fixed", total_chunks=1, session_id="a", uploaded_at=(now-timedelta(hours=25)).replace(tzinfo=None)),
        Document(filename="new", file_type="txt", chunk_strategy="fixed", total_chunks=1, session_id="a", uploaded_at=(now-timedelta(hours=2)).replace(tzinfo=None)),
    ])
    db.commit()
    monkeypatch.setattr(cleanup, "SessionLocal", lambda: db)
    calls=[]
    monkeypatch.setattr(cleanup, "purge_legacy_vectors", lambda: None)
    monkeypatch.setattr(cleanup, "delete_document_vectors", calls.append)
    # Run with the same in-memory session each time.
    assert cleanup.cleanup_expired_documents(now) == 1
    assert len(calls) == 1
    assert [d.filename for d in db.query(Document).all()] == ["new"]
    assert cleanup.cleanup_expired_documents(now) == 0


def test_upload_rejects_missing_or_invalid_session():
    client = _client(_database())
    assert client.post("/ingest/upload", data={"strategy": "fixed"}).status_code == 422
    assert client.post("/ingest/upload", data={"strategy": "fixed", "session_id": "invalid"}).status_code == 422
