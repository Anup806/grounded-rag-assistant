from fastapi import APIRouter, Depends, HTTPException
from qdrant_client.http.exceptions import ResponseHandlingException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.crud import (
    get_latest_booking_by_session_id,
    save_booking,
    update_booking_fields,
)
from app.db.database import get_db
from app.services.booking import (
    extract_booking_fields,
    extract_booking_corrections,
    format_booking_date,
    is_appointment_booking_request,
    is_appointment_status_query,
    is_booking_cancellation,
    is_booking_reply,
)
from app.services.booking_state import (
    clear_booking_state,
    clear_pending_booking,
    consume_recent_confirmation,
    get_pending_booking,
    has_pending_booking,
    save_recent_confirmation,
    save_pending_booking,
)
from app.services.guardrails import GUARD_REFUSAL, is_unsafe_user_input
from app.services.memory import append_to_history, clear_history, get_chat_history
from app.services.rag import generate_rag_response

_BOOKING_FIELDS: tuple[str, ...] = ("name", "email", "date", "time")

router = APIRouter(prefix="/chat", tags=["Conversational RAG"])


# ── Request / Response schemas ──────────────────────────────────────────────


class ChatRequest(BaseModel):
    session_id: str
    message: str


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.post("/message", summary="Send a message to the RAG assistant")
async def chat_message(
    request: ChatRequest,
    db: Session = Depends(get_db),
) -> dict:
    """
    Send a message and receive a RAG-powered response.

    Behaviour:
    - Unsafe messages are refused before booking extraction, retrieval, or memory writes.
    - Appointment requests and pending appointment turns stay in the booking flow.
      The LLM extracts fields, and Python saves only complete appointments.
    - Appointment status questions are answered from saved database records.
    - If an appointment is incomplete, the user is asked for the missing fields.
    - Otherwise, the custom RAG pipeline retrieves relevant document chunks
      and generates a grounded answer, which is checked before returning it.

    Conversation history is stored in Redis per session_id.
    A new session_id is created by POST /session and supplied by the browser.
    """
    session_id = request.session_id

    recent_confirmation_id = consume_recent_confirmation(session_id)

    # Guard the raw user message before it reaches the booking extractor,
    # conversation history, retrieval, or the response model.
    if is_unsafe_user_input(request.message):
        return {
            "session_id": session_id,
            "response": GUARD_REFUSAL,
            "booking": None,
            "sources": [],
        }

    if recent_confirmation_id is not None:
        latest_booking = get_latest_booking_by_session_id(db, session_id)
        if latest_booking and latest_booking.id == recent_confirmation_id:
            current_booking = {
                "name": latest_booking.name,
                "email": latest_booking.email,
                "date": latest_booking.date,
                "time": latest_booking.time,
            }
            corrections, is_correction = extract_booking_corrections(
                request.message,
                current_booking,
            )
            if is_correction:
                if corrections:
                    updated_booking = update_booking_fields(
                        db,
                        latest_booking,
                        corrections,
                    )
                    response_text = (
                        f"Appointment updated successfully for "
                        f"{format_booking_date(updated_booking.date)} "
                        f"at {updated_booking.time}."
                    )
                    booking_data = {
                        "id": updated_booking.id,
                        "name": updated_booking.name,
                        "email": updated_booking.email,
                        "date": updated_booking.date,
                        "time": updated_booking.time,
                    }
                elif "date" in request.message.casefold():
                    response_text = "Please provide a full valid date in DD/MM/YYYY format."
                    booking_data = None
                    save_recent_confirmation(session_id, recent_confirmation_id)
                else:
                    response_text = "Please provide a valid corrected value for that appointment field."
                    booking_data = None
                    save_recent_confirmation(session_id, recent_confirmation_id)
                append_to_history(session_id, request.message, response_text)
                return {
                    "session_id": session_id,
                    "response": response_text,
                    "booking": booking_data,
                    "sources": [],
                }

    # Continue an existing appointment flow even when the current message is
    # only an answer to a follow-up question (for example, just an email or time).
    pending: dict[str, str | None] = get_pending_booking(session_id)
    has_pending_flow = has_pending_booking(session_id)

    if is_booking_cancellation(request.message):
        if has_pending_flow:
            clear_pending_booking(session_id)
            response_text = "The pending appointment request was cancelled."
        else:
            response_text = "There is no pending appointment request to cancel."
        append_to_history(session_id, request.message, response_text)
        return {"session_id": session_id, "response": response_text, "booking": None, "sources": []}

    # Status answers come from persisted database rows, never from the RAG LLM.
    if is_appointment_status_query(request.message):
        saved_booking = get_latest_booking_by_session_id(db, session_id)
        if saved_booking:
            saved_booking_data = {
                "id": saved_booking.id,
                "name": saved_booking.name,
                "email": saved_booking.email,
                "date": saved_booking.date,
                "time": saved_booking.time,
            }
            response_text = (
                f"Your appointment is confirmed for "
                f"{format_booking_date(saved_booking.date)} "
                f"at {saved_booking.time}."
            )
        else:
            saved_booking_data = None
            response_text = "There is no confirmed appointment for this chat yet."
        append_to_history(session_id, request.message, response_text)
        return {
            "session_id": session_id,
            "response": response_text,
            "booking": saved_booking_data,
            "sources": [],
        }

    # ── Appointment detection first ──────────────────────────────────────────
    # The LLM extracts fields from ONLY this message (no history replay —
    # that was causing the model to anchor on its own previous "still need"
    # replies). Python merges the result into whatever was already collected
    # for this session and deterministically checks completeness.
    explicit_booking_request = is_appointment_booking_request(request.message)
    missing_slots = {field for field in _BOOKING_FIELDS if not pending.get(field)}
    booking_reply = has_pending_flow and is_booking_reply(request.message, missing_slots)
    extracted = (
        extract_booking_fields(
            request.message,
            missing_slots,
            allow_unlabeled_name=booking_reply,
        )
        if explicit_booking_request or booking_reply
        else {}
    )
    has_detail = any(extracted.get(field) for field in _BOOKING_FIELDS)
    booking_turn = explicit_booking_request or booking_reply or (has_detail and all(extracted.get(field) for field in _BOOKING_FIELDS))

    booking_confirmed: dict | None = None
    # Citations only ever come from an actual RAG lookup — a booking-flow
    # turn (confirmed or still collecting fields) never has document sources.
    sources: list[dict] = []

    if booking_turn:
        # A valid newly extracted field corrects the prior value. Invalid or
        # absent fields do not erase previously valid data.
        merged: dict[str, str | None] = {
            field: extracted.get(field) or pending[field] for field in _BOOKING_FIELDS
        }
        missing: list[str] = [f for f in _BOOKING_FIELDS if not merged[f]]

        if not missing:
            # Save once. A retry after a completed turn cannot create a duplicate.
            existing = get_latest_booking_by_session_id(db, session_id)
            booking = existing if existing and all(
                getattr(existing, field) == merged[field] for field in _BOOKING_FIELDS
            ) else save_booking(
                db=db, session_id=session_id, name=merged["name"], email=merged["email"],
                date=merged["date"], time=merged["time"],
            )
            clear_pending_booking(session_id)
            save_recent_confirmation(session_id, booking.id)
            response_text = (
                f"Your appointment is booked successfully. This app does not send emails.\n"
                f"Name:  {merged['name']}\n"
                f"Email: {merged['email']}\n"
                f"Date:  {format_booking_date(merged['date'])}\n"
                f"Time:  {merged['time']}\n"
                f"Appointment ID: {booking.id}\n\n"
                "Let me know if you need anything else."
            )
            booking_confirmed = {"id": booking.id, **merged}
        else:
            # Still incomplete — persist progress and ask for what's left
            save_pending_booking(session_id, merged)
            response_text = f"To book an appointment I still need valid: {', '.join(missing)}. "
            if "date" in missing:
                response_text += "Please use DD/MM/YYYY for the date. "
            response_text += (
                "Please provide the missing information, or say ‘cancel booking’ to abandon it."
            )

    else:
        # ── Normal RAG query ─────────────────────────────────────────────────
        try:
            rag_result: dict = generate_rag_response(
                user_query=request.message,
                session_id=session_id,
            )
        except ResponseHandlingException as exc:
            raise HTTPException(
                status_code=503,
                detail="Qdrant is unavailable. Start the vector database and try again.",
            ) from exc
        response_text = rag_result["answer"]
        sources = rag_result["sources"]

    # Persist this turn to Redis
    append_to_history(session_id, request.message, response_text)

    return {
        "session_id": session_id,
        "response": response_text,
        "booking": booking_confirmed,
        "sources": sources,
    }


@router.get("/history/{session_id}", summary="Retrieve conversation history")
async def get_history(session_id: str) -> dict:
    """
    Return the full conversation history for a given session.

    Args:
        session_id: The session identifier returned by /chat/message.
    """
    history = get_chat_history(session_id)
    return {
        "total_messages": len(history),
        "history": history,
    }


@router.delete("/history/{session_id}", summary="Clear chat history")
async def clear_session_history(session_id: str) -> dict:
    deleted = clear_history(session_id)
    clear_booking_state(session_id)
    return {
        "session_id": session_id,
        "deleted": bool(deleted),
        "message": "Chat history and unfinished booking state cleared.",
    }


@router.get("/bookings/{session_id}", summary="Get appointment for this chat session")
async def get_session_booking(session_id: str, db: Session = Depends(get_db)) -> dict:
    booking = get_latest_booking_by_session_id(db, session_id)
    if not booking:
        return {"booking": None}
    return {"booking": {"id": booking.id, "name": booking.name, "date": booking.date, "time": booking.time}}
