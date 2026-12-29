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
from app.services import booking_state, cleanup, memory, rag


def _client(db_session):
    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    return TestClient(app)


def _database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


class _MemoryRedis:
    def __init__(self):
        self.values = {}

    def set(self, key, value, ex=None):
        self.values[key] = str(value)
        return True

    def get(self, key):
        return self.values.get(key)

    def getdel(self, key):
        return self.values.pop(key, None)

    def exists(self, key):
        return key in self.values

    def delete(self, key):
        return int(self.values.pop(key, None) is not None)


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


def test_clear_chat_deletes_only_the_requested_session(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    other_session_id = str(uuid4())
    booking = Booking(
        session_id=session_id,
        name="Saved Person",
        email="saved@example.com",
        date="2026-07-20",
        time="15:00",
    )
    db.add(booking)
    db.commit()

    redis_client = _MemoryRedis()
    monkeypatch.setattr(memory, "_get_redis", lambda: redis_client)
    monkeypatch.setattr(booking_state, "_get_redis", lambda: redis_client)
    memory.save_chat_history(session_id, [{"role": "user", "content": "old message"}])
    memory.save_chat_history(other_session_id, [{"role": "user", "content": "other message"}])
    booking_state.save_pending_booking(
        session_id,
        {"name": "Draft Person", "email": None, "date": None, "time": None},
    )
    booking_state.save_pending_booking(
        other_session_id,
        {"name": "Other Person", "email": None, "date": None, "time": None},
    )
    booking_state.save_recent_confirmation(session_id, booking.id)
    booking_state.save_recent_confirmation(other_session_id, 999)

    response = _client(db).delete(f"/chat/history/{session_id}")

    assert response.status_code == 200
    result = response.json()
    assert result["session_id"] == session_id
    assert result["deleted"] is True
    assert "cleared" in result["message"].lower()
    assert memory.get_chat_history(session_id) == []
    assert memory.get_chat_history(other_session_id) == [
        {"role": "user", "content": "other message"},
    ]
    assert not booking_state.has_pending_booking(session_id)
    assert booking_state.has_pending_booking(other_session_id)
    assert booking_state.consume_recent_confirmation(session_id) is None
    assert booking_state.consume_recent_confirmation(other_session_id) == 999
    assert db.query(Booking).filter_by(session_id=session_id).one().id == booking.id


def test_clear_chat_clears_booking_state_when_history_is_missing(monkeypatch):
    session_id = str(uuid4())
    redis_client = _MemoryRedis()
    monkeypatch.setattr(memory, "_get_redis", lambda: redis_client)
    monkeypatch.setattr(booking_state, "_get_redis", lambda: redis_client)
    booking_state.save_pending_booking(
        session_id,
        {"name": "Draft Person", "email": None, "date": None, "time": None},
    )
    booking_state.save_recent_confirmation(session_id, 123)

    response = _client(_database()).delete(f"/chat/history/{session_id}")

    assert response.status_code == 200
    assert response.json()["deleted"] is False
    assert not booking_state.has_pending_booking(session_id)
    assert booking_state.consume_recent_confirmation(session_id) is None
    assert response.json()["session_id"] == session_id


def test_clear_chat_reports_history_delete_failure(monkeypatch):
    session_id = str(uuid4())
    redis_client = _MemoryRedis()
    monkeypatch.setattr(booking_state, "_get_redis", lambda: redis_client)
    booking_state.save_pending_booking(
        session_id,
        {"name": "Draft Person", "email": None, "date": None, "time": None},
    )
    booking_state.save_recent_confirmation(session_id, 456)

    def fail_clear_history(_session_id):
        raise RuntimeError("Redis unavailable")

    monkeypatch.setattr(conversation, "clear_history", fail_clear_history, raising=False)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.delete(f"/chat/history/{session_id}")

    assert response.status_code == 500
    assert booking_state.has_pending_booking(session_id)
    assert booking_state.consume_recent_confirmation(session_id) == 456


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


def test_booking_reply_accepts_time_without_connector():
    from app.services.booking import is_booking_reply

    missing_time = {"time"}
    assert is_booking_reply("time 20:55", missing_time)
    assert is_booking_reply("time is 20:55", missing_time)
    assert is_booking_reply("time: 20:55", missing_time)


def test_booking_date_uses_day_month_year_order():
    from app.services.booking import extract_booking_fields

    assert extract_booking_fields("date: 05/09/2026")["date"] == "2026-09-05"


def test_booking_request_with_name_is_not_status_query():
    from app.services.booking import is_appointment_booking_request, is_appointment_status_query

    message = "My name is Sarisma Bhujel, I want to book an appointment"
    assert is_appointment_booking_request(message)
    assert not is_appointment_status_query(message)


def test_booking_request_with_name_routes_to_booking_and_retains_name(monkeypatch):
    db = _database()
    client = _client(db)
    session_id = str(uuid4())
    pending = {}
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "has_pending_booking", lambda _: False)
    monkeypatch.setattr(
        conversation,
        "get_pending_booking",
        lambda _: {"name": None, "email": None, "date": None, "time": None},
    )
    monkeypatch.setattr(conversation, "save_pending_booking", lambda _, state: pending.update(state))

    response = client.post(
        "/chat/message",
        json={
            "session_id": session_id,
            "message": "My name is Sarisma Bhujel, I want to book an appointment",
        },
    )

    assert response.status_code == 200
    assert "email, date, time" in response.json()["response"]
    assert pending["name"] == "Sarisma Bhujel"


def test_initial_booking_request_does_not_infer_name_from_request(monkeypatch):
    db = _database()
    client = _client(db)
    session_id = str(uuid4())
    pending = {}
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "has_pending_booking", lambda _: False)
    monkeypatch.setattr(
        conversation,
        "get_pending_booking",
        lambda _: {"name": None, "email": None, "date": None, "time": None},
    )
    monkeypatch.setattr(conversation, "save_pending_booking", lambda _, state: pending.update(state))

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "I want to book appointment"},
    )

    assert response.status_code == 200
    assert "name, email, date, time" in response.json()["response"]
    assert pending["name"] is None


def test_pending_booking_accepts_standalone_name_reply(monkeypatch):
    db = _database()
    client = _client(db)
    session_id = str(uuid4())
    pending = {"name": None, "email": None, "date": None, "time": None}
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "has_pending_booking", lambda _: True)
    monkeypatch.setattr(conversation, "get_pending_booking", lambda _: pending.copy())
    monkeypatch.setattr(conversation, "save_pending_booking", lambda _, state: pending.update(state))

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "Alex Smith"},
    )

    assert response.status_code == 200
    assert "email, date, time" in response.json()["response"]
    assert pending["name"] == "Alex Smith"


def test_appointment_status_question_still_matches():
    from app.services.booking import is_appointment_status_query

    assert is_appointment_status_query("Is my appointment confirmed?")


def _prepare_booking_correction(monkeypatch, db):
    redis_client = _MemoryRedis()
    monkeypatch.setattr(booking_state, "_get_redis", lambda: redis_client)
    monkeypatch.setattr(conversation, "append_to_history", lambda *args: None)
    monkeypatch.setattr(conversation, "generate_rag_response", lambda **_: {"answer": "RAG answer.", "sources": []})
    return redis_client, _client(db)


def _add_booking(db, session_id, *, date_value="2026-01-28", name="Sarisma Bhujel"):
    booking = Booking(
        session_id=session_id,
        name=name,
        email="saru@example.com",
        date=date_value,
        time="20:50",
    )
    db.add(booking)
    db.commit()
    db.refresh(booking)
    return booking


def test_final_time_reply_saves_and_confirms_booking(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    redis_client, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(
        conversation,
        "generate_rag_response",
        lambda **_: (_ for _ in ()).throw(AssertionError("booking reply reached RAG")),
    )
    booking_state.save_pending_booking(
        session_id,
        {
            "name": "Hajur Anup",
            "email": "hjranup@gmail.com",
            "date": "2026-09-05",
            "time": None,
        },
    )

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "time 20:55"},
    )

    assert response.status_code == 200
    assert "Your appointment is booked successfully" in response.json()["response"]
    assert "Date:  05/09/2026" in response.json()["response"]
    assert "Let me know if you need anything else." in response.json()["response"]
    assert response.json()["booking"]["date"] == "2026-09-05"
    assert response.json()["booking"]["time"] == "20:55"
    assert db.query(Booking).filter_by(session_id=session_id).count() == 1
    assert f"booking_pending:{session_id}" not in redis_client.values


def test_missing_date_prompt_includes_day_month_year(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    _, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "I want to book an appointment"},
    )

    assert response.status_code == 200
    assert "DD/MM/YYYY" in response.json()["response"]


def test_status_reply_formats_date_day_month_year(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    _add_booking(db, session_id, date_value="2026-09-05")
    _, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "Is my appointment confirmed?"},
    )

    assert response.status_code == 200
    assert "05/09/2026" in response.json()["response"]
    assert response.json()["booking"]["date"] == "2026-09-05"


def test_invalid_time_reply_does_not_save_booking(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    redis_client, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    monkeypatch.setattr(
        conversation,
        "generate_rag_response",
        lambda **_: (_ for _ in ()).throw(AssertionError("booking reply reached RAG")),
    )
    booking_state.save_pending_booking(
        session_id,
        {
            "name": "Hajur Anup",
            "email": "hjranup@gmail.com",
            "date": "2026-09-05",
            "time": None,
        },
    )

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "time 99:99"},
    )

    assert response.status_code == 200
    assert "time" in response.json()["response"]
    assert db.query(Booking).filter_by(session_id=session_id).count() == 0
    assert booking_state.get_pending_booking(session_id)["time"] is None


def test_time_reply_cannot_fill_missing_name_with_time_text(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    _, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    booking_state.save_pending_booking(
        session_id,
        {
            "name": None,
            "email": "hjranup@gmail.com",
            "date": "2026-09-05",
            "time": None,
        },
    )

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "time noon"},
    )

    assert response.status_code == 200
    assert "name" in response.json()["response"]
    assert db.query(Booking).filter_by(session_id=session_id).count() == 0
    pending = booking_state.get_pending_booking(session_id)
    assert pending["name"] is None
    assert pending["time"] == "12:00"


def test_immediate_year_correction_updates_booking_and_preserves_other_fields(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    booking = _add_booking(db, session_id)
    redis_client, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    booking_state.save_recent_confirmation(session_id, booking.id)

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "No, my date is 2027"},
    )

    db.refresh(booking)
    assert response.status_code == 200
    assert response.json()["booking"] == {
        "id": booking.id,
        "name": "Sarisma Bhujel",
        "email": "saru@example.com",
        "date": "2027-01-28",
        "time": "20:50",
    }
    assert "name" not in response.json()["response"].lower()
    assert "email" not in response.json()["response"].lower()
    assert "28/01/2027" in response.json()["response"]
    assert booking.date == "2027-01-28"
    assert redis_client.values == {}


def test_invalid_year_correction_requests_full_date_then_updates(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    booking = _add_booking(db, session_id, date_value="2024-02-29")
    _, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    booking_state.save_recent_confirmation(session_id, booking.id)

    response = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "No, my date is 2025"},
    )

    db.refresh(booking)
    assert "full valid date" in response.json()["response"].lower()
    assert booking.date == "2024-02-29"

    follow_up = client.post(
        "/chat/message",
        json={"session_id": session_id, "message": "2025-03-01"},
    )

    db.refresh(booking)
    assert follow_up.json()["booking"]["date"] == "2025-03-01"
    assert booking.date == "2025-03-01"


def test_non_correction_consumes_post_confirmation_window(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    booking = _add_booking(db, session_id)
    redis_client, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    booking_state.save_recent_confirmation(session_id, booking.id)

    client.post("/chat/message", json={"session_id": session_id, "message": "Summarize my document"})
    assert redis_client.values == {}
    client.post("/chat/message", json={"session_id": session_id, "message": "No, my date is 2027"})

    db.refresh(booking)
    assert booking.date == "2026-01-28"


def test_unsafe_next_turn_consumes_post_confirmation_window(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    booking = _add_booking(db, session_id)
    redis_client, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda message: message == "unsafe input")
    booking_state.save_recent_confirmation(session_id, booking.id)

    refusal = client.post("/chat/message", json={"session_id": session_id, "message": "unsafe input"})
    assert refusal.json()["response"] == "Sorry, I cannot help with that request."
    assert redis_client.values == {}
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    client.post("/chat/message", json={"session_id": session_id, "message": "No, my date is 2027"})

    db.refresh(booking)
    assert booking.date == "2026-01-28"


def test_correction_marker_must_match_latest_session_booking(monkeypatch):
    db = _database()
    session_id = str(uuid4())
    older = _add_booking(db, session_id, date_value="2026-01-28", name="First Name")
    latest = _add_booking(db, session_id, date_value="2026-02-10", name="Latest Name")
    _, client = _prepare_booking_correction(monkeypatch, db)
    monkeypatch.setattr(conversation, "is_unsafe_user_input", lambda _: False)
    booking_state.save_recent_confirmation(session_id, older.id)

    client.post("/chat/message", json={"session_id": session_id, "message": "No, my date is 2027"})

    db.refresh(older)
    db.refresh(latest)
    assert older.date == "2026-01-28"
    assert latest.date == "2026-02-10"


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
    monkeypatch.setattr(conversation, "extract_booking_fields", lambda msg, missing=None, **_: msg)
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
        monkeypatch.setattr(conversation, "extract_booking_fields", lambda _msg, missing=None, f=fields, **_: f)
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
