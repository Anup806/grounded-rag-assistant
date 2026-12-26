import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import admin, conversation, ingestion
from app.db.database import get_db
from app.db.models import Base, Booking, Document
from app.main import app
from app.main import log_session_created
from app.services import cleanup, memory, rag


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
    monkeypatch.setattr(admin.settings, "ADMIN_API_KEY", "test-secret")
    client = _client(db)
    own = client.get("/chat/bookings/session-a")
    assert own.status_code == 200 and own.json()["booking"]["name"] == "A"
    assert client.get("/admin/bookings").status_code == 401
    assert client.get("/admin/bookings", headers={"X-Admin-API-Key": "wrong"}).status_code == 401
    response = client.get("/admin/bookings", headers={"X-Admin-API-Key": "test-secret"})
    assert response.json()["total"] == 2
    assert response.json()["bookings"][0]["session_id"] in {"session-a", "session-b"}
    deleted = client.delete(
        f"/admin/bookings/{db.query(Booking).first().id}",
        headers={"X-Admin-API-Key": "test-secret"},
    )
    assert deleted.status_code == 200
    assert db.query(Booking).count() == 1
    assert client.delete("/admin/bookings/999", headers={"X-Admin-API-Key": "test-secret"}).status_code == 404


def test_admin_lists_and_deletes_session_histories_without_session_query(monkeypatch):
    monkeypatch.setattr(admin.settings, "ADMIN_API_KEY", "test-secret")
    histories = [
        {"session_id": "session-a", "history": [{"role": "user", "content": "hello"}]},
        {"session_id": "session-b", "history": [{"role": "assistant", "content": "hi"}]},
    ]
    deleted_sessions = []
    monkeypatch.setattr(admin, "list_chat_histories", lambda: histories)
    monkeypatch.setattr(admin, "clear_history", lambda session_id: deleted_sessions.append(session_id) or 1)
    client = _client(_database())
    headers = {"X-Admin-API-Key": "test-secret"}

    response = client.get("/admin/sessions", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"total": 2, "sessions": histories}
    assert client.get("/admin/sessions").status_code == 401

    deleted = client.delete("/admin/sessions/session-a", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted_sessions == ["session-a"]


def test_list_chat_histories_includes_session_ids(monkeypatch):
    class FakeRedis:
        values = {
            "chat:session-a": '[{"role":"user","content":"hello"}]',
            "chat:session-b": '[{"role":"assistant","content":"hi"}]',
        }

        def scan_iter(self, match):
            assert match == "chat:*"
            return iter(self.values)

        def get(self, key):
            return self.values[key]

    monkeypatch.setattr(memory, "_get_redis", lambda: FakeRedis())
    assert memory.list_chat_histories() == [
        {"session_id": "session-a", "history": [{"role": "user", "content": "hello"}]},
        {"session_id": "session-b", "history": [{"role": "assistant", "content": "hi"}]},
    ]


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


def test_booking_fields_are_normalized_from_each_message():
    from app.services.booking import extract_booking_fields

    assert extract_booking_fields("my name is Alex Smith") == {"name": "Alex Smith", "email": None, "date": None, "time": None}
    assert extract_booking_fields("contact is Alex Smith") ["name"] == "Alex Smith"
    assert extract_booking_fields("date of appointment is July 20, 2027") ["date"] == "2027-07-20"
    assert extract_booking_fields("please use 3:30 pm") ["time"] == "15:30"


def test_booking_pending_does_not_hijack_unrelated_turn(monkeypatch):
    db = _database()
    client = _client(db)
    session_id = str(uuid4())
    state = {"name": "Alex Smith", "email": None, "date": None, "time": None}
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "has_pending_booking", lambda _: True)
    monkeypatch.setattr(conversation, "get_pending_booking", lambda _: state.copy())
    monkeypatch.setattr(conversation, "is_appointment_booking_request", lambda _: False)
    monkeypatch.setattr(conversation, "is_booking_reply", lambda *_: False)
    monkeypatch.setattr(conversation, "generate_rag_response", lambda **_: {"answer": "Here is the summary.", "sources": []})
    saved = []
    monkeypatch.setattr(conversation, "save_pending_booking", lambda sid, value: saved.append(value))
    response = client.post("/chat/message", json={"session_id": session_id, "message": "Summarize my document"})
    assert response.json()["response"] == "Here is the summary."
    assert not saved
    assert state["name"] == "Alex Smith"


def test_pending_booking_cancellation(monkeypatch):
    db = _database()
    client = _client(db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "has_pending_booking", lambda _: True)
    monkeypatch.setattr(conversation, "get_pending_booking", lambda _: {"name": None, "email": None, "date": None, "time": None})
    cleared = []
    monkeypatch.setattr(conversation, "clear_pending_booking", cleared.append)
    response = client.post("/chat/message", json={"session_id": str(uuid4()), "message": "cancel my booking"})
    assert "cancelled" in response.json()["response"]
    assert len(cleared) == 1


def test_booking_flow_merges_corrections_and_saves_once(monkeypatch):
    db = _database()
    client = _client(db)
    session_id = str(uuid4())
    state = {"name": None, "email": None, "date": None, "time": None}
    pending = {session_id: False}
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "is_appointment_status_query", lambda _: False)
    monkeypatch.setattr(conversation, "is_booking_cancellation", lambda _: False)
    monkeypatch.setattr(conversation, "get_pending_booking", lambda _: state.copy())
    monkeypatch.setattr(conversation, "has_pending_booking", lambda _: pending[session_id])
    monkeypatch.setattr(conversation, "is_booking_reply", lambda *_: True)
    monkeypatch.setattr(conversation, "is_appointment_booking_request", lambda _: True)
    monkeypatch.setattr(conversation, "extract_booking_fields", lambda msg, missing=None: msg)
    def save_state(sid, value):
        state.update(value)
        pending[sid] = True
    monkeypatch.setattr(conversation, "save_pending_booking", save_state)
    monkeypatch.setattr(conversation, "clear_pending_booking", lambda sid: pending.update({sid: False}))
    saved = []
    original_save = conversation.save_booking
    def counted_save(**kwargs):
        saved.append(kwargs.copy())
        return original_save(**kwargs)
    monkeypatch.setattr(conversation, "save_booking", counted_save)

    turns = [
        {"name": "Alex Smith"},
        {"name": "Alexandra Smith"},
        {"email": "alex@example.com"},
        {"date": "2027-07-20"},
        {"time": "15:30"},
    ]
    # Each extraction result represents independently validated current-message fields.
    for fields in turns:
        monkeypatch.setattr(conversation, "extract_booking_fields", lambda _msg, missing=None, f=fields: f)
        response = client.post("/chat/message", json={"session_id": session_id, "message": "booking detail"})
    assert len(saved) == 1
    assert response.json()["booking"]["name"] == "Alexandra Smith"
    assert not pending[session_id]


def test_new_session_endpoint_returns_uuid4(monkeypatch):
    class FakeRedis:
        values = {}
        def get(self, key): return self.values.get(key)
        def set(self, key, value, nx=False, ex=None):
            if nx and key in self.values: return False
            self.values[key] = value
            return True
    from app import main
    monkeypatch.setattr(main, "_session_redis", FakeRedis())
    client = _client(_database())
    init_key = str(uuid4())
    response = client.post("/session", headers={"Idempotency-Key": init_key})
    assert response.status_code == 200
    assert uuid4().__class__(response.json()["session_id"]).version == 4
    retry = client.post("/session", headers={"Idempotency-Key": init_key})
    assert retry.json() == response.json()


def test_session_logging_redacts_outside_development(monkeypatch, caplog):
    session_id = str(uuid4())
    from app.main import settings
    caplog.set_level(logging.INFO, logger="app.main")
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "LOG_SESSION_IDS", False)
    log_session_created(session_id)
    assert session_id not in caplog.text
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    log_session_created(session_id)
    assert session_id in caplog.text
