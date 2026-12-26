import secrets

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.crud import delete_booking_by_id, get_all_bookings
from app.db.database import get_db
from app.services.memory import clear_history, list_chat_histories


def require_admin(x_admin_api_key: str | None = Header(default=None)) -> None:
    expected = settings.ADMIN_API_KEY
    if not expected or not x_admin_api_key or not secrets.compare_digest(x_admin_api_key, expected):
        raise HTTPException(status_code=401, detail="Invalid admin credentials.")


router = APIRouter(
    prefix="/admin",
    tags=["Admin"],
    dependencies=[Depends(require_admin)],
)


@router.get("/sessions", summary="List all chat histories and session IDs")
async def list_sessions() -> dict:
    sessions = list_chat_histories()
    return {"total": len(sessions), "sessions": sessions}


@router.delete("/sessions/{session_id}", summary="Delete a session's chat history")
async def delete_session_history(session_id: str) -> dict:
    deleted = clear_history(session_id)
    return {
        "session_id": session_id,
        "deleted": bool(deleted),
        "message": "Chat history deleted." if deleted else "No chat history found.",
    }


@router.get("/bookings", summary="List all appointment bookings")
async def list_bookings(db: Session = Depends(get_db)) -> dict:
    bookings = get_all_bookings(db)
    return {
        "total": len(bookings),
        "bookings": [
            {
                "id": booking.id,
                "session_id": booking.session_id,
                "name": booking.name,
                "email": booking.email,
                "date": booking.date,
                "time": booking.time,
                "created_at": str(booking.created_at),
            }
            for booking in bookings
        ],
    }


@router.delete("/bookings/{booking_id}", summary="Delete one appointment booking")
async def remove_booking(booking_id: int, db: Session = Depends(get_db)) -> dict:
    if not delete_booking_by_id(db, booking_id):
        raise HTTPException(status_code=404, detail="Appointment booking not found.")
    return {"booking_id": booking_id, "message": "Appointment booking deleted."}
