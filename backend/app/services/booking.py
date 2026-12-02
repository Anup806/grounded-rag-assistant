import json
import re

from groq import Groq

from app.core.config import settings

_groq_client: Groq | None = None

_APPOINTMENT_TERM = re.compile(r"\bappoint(?:ments?|mennts?)\b", re.IGNORECASE)
_BOOKING_ACTION = re.compile(
    r"\b(?:book(?:ing)?|schedule|scheduling|reserve|reschedule|confirm|cancel|"
    r"make|arrange|create|set\s+up)\b",
    re.IGNORECASE,
)
_APPOINTMENT_DESIRE = re.compile(
    r"\b(?:want|need|would\s+like|could\s+i|can\s+i)\b.{0,50}\bappoint(?:ments?|mennts?)\b",
    re.IGNORECASE,
)
_STATUS_QUERY = re.compile(
    r"\b(?:is|was|has|did|when|what time|status)\b.{0,60}\b(?:my\s+)?appointment\b"
    r"|\bappointment\b.{0,60}\b(?:booked|confirmed|scheduled|status)\b",
    re.IGNORECASE,
)
_EMAIL_MENTION = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_NAME_CUE = re.compile(r"\bmy\s+name\s+is\b|\bname\s*:", re.IGNORECASE)
_DATE_MENTION = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b",
    re.IGNORECASE,
)
_CLOCK_TIME_MENTION = re.compile(
    r"\b(?:[01]?\d|2[0-3])(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)\b"
    r"|\b(?:[01]\d|2[0-3]):[0-5]\d\b",
    re.IGNORECASE,
)
_BOOKING_DETAIL = re.compile(
    _EMAIL_MENTION.pattern + "|" + _NAME_CUE.pattern,
    re.IGNORECASE,
)

# NOTE: this prompt deliberately does NOT see conversation history, and does
# NOT try to decide "is the booking complete" — it only extracts whatever
# fields are explicitly present in the single message it is given. State
# accumulation and completeness checks are handled deterministically in
# Python (see app/services/booking_state.py + conversation.py), not by the
# LLM. This avoids the model anchoring on its own previous replies when
# history is replayed back into its context turn after turn.
_EXTRACTION_SYSTEM_PROMPT = """You are a slot-extraction assistant for appointment booking. \
Look ONLY at the message you are given — you have no memory of earlier messages, that is \
handled elsewhere. Extract any of these four fields if explicitly present in THIS message: \
name, email, date, time.

Also set "intent" to true if this message expresses a wish to book/schedule an appointment, \
OR if it supplies booking-related info (name/email/date/time) even without saying "book" \
explicitly. Otherwise set "intent" to false.

Respond ONLY with raw JSON in exactly this shape, using null for any field not present in \
THIS message:
{"intent": true, "name": null, "email": null, "date": "YYYY-MM-DD", "time": "HH:MM"}

Rules:
- Convert dates to YYYY-MM-DD and times to 24-hour HH:MM.
- Only extract values explicitly stated in this message. Do not infer a missing date or time.
- "now" or "right now" is not a time slot; a time must include a specific clock time.
- If a date is mentioned without a year, still convert what you can (month/day) and leave \
the year out only if truly ambiguous — do not discard the whole field over a missing year.
- If nothing booking-related is present, respond:
  {"intent": false, "name": null, "email": null, "date": null, "time": null}
- Return ONLY raw JSON. No explanation, no markdown, no code fences."""


def _get_groq() -> Groq:
    """Return a shared Groq client instance."""
    global _groq_client
    if _groq_client is None:
        _groq_client = Groq(api_key=settings.GROQ_API_KEY)
    return _groq_client


def is_appointment_booking_request(message: str) -> bool:
    """Recognize appointment flow/status messages without relying on an LLM."""
    if _STATUS_QUERY.search(message):
        return True
    return bool(
        _APPOINTMENT_TERM.search(message)
        and (_BOOKING_ACTION.search(message) or _APPOINTMENT_DESIRE.search(message))
    )


def is_appointment_status_query(message: str) -> bool:
    """Detect questions about whether or when this session's appointment is booked."""
    return bool(_STATUS_QUERY.search(message))


def contains_booking_detail(message: str) -> bool:
    """Recognize a clearly labeled name or email sent as a booking detail."""
    return bool(
        _BOOKING_DETAIL.search(message)
        or _DATE_MENTION.search(message)
        or _CLOCK_TIME_MENTION.search(message)
    )


def extract_booking_fields(user_message: str) -> dict:
    """
    Extract explicitly stated booking fields from one message only.

    Every message is send to POST /chat/message endpoints is first passed to the LLM through the function and the LLM checks whether the message:
    1. Express a wish to book or schedule an appointment
    2. contains booking information such as a name, email, date or time

    Extract booking-related fields from a SINGLE message only — no history.

    Args:
        user_message: The current turn's raw message text.

    Returns:
        Dict: {"intent": bool, "name": str|None, "email": str|None,
               "date": str|None, "time": str|None}
    """
    client = _get_groq()
    response = client.chat.completions.create(
        model=settings.GROQ_MODEL,
        messages=[
            # The actual single-turn LLM call is done from here 
            {"role": "system", "content": _EXTRACTION_SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.0,
        max_tokens=150,
    )

    raw: str = response.choices[0].message.content.strip()
    raw = re.sub(r"```json|```", "", raw).strip()

    try:
        result: dict = json.loads(raw)
    except json.JSONDecodeError:
        result = {}
    if not isinstance(result, dict):
        result = {}

    # Never accept a slot the current message did not actually state. The LLM
    # may normalize explicit dates/times, but it must not invent them.
    message_lower = user_message.lower()
    extracted_name = result.get("name")
    extracted_email = result.get("email")
    extracted_date = result.get("date")
    extracted_time = result.get("time")
    extracted_name = extracted_name.strip() if isinstance(extracted_name, str) else None
    extracted_email = extracted_email.strip() if isinstance(extracted_email, str) else None
    extracted_date = extracted_date.strip() if isinstance(extracted_date, str) else None
    extracted_time = extracted_time.strip() if isinstance(extracted_time, str) else None

    if extracted_name and extracted_name.lower() not in message_lower:
        extracted_name = None
    if extracted_email and extracted_email.lower() not in message_lower:
        extracted_email = None
    if extracted_date and not _DATE_MENTION.search(user_message):
        extracted_date = None
    if extracted_time and not _CLOCK_TIME_MENTION.search(user_message):
        extracted_time = None

    # Defensive defaults so callers never hit a KeyError
    return {
        "intent": bool(result.get("intent", False)),
        "name": extracted_name,
        "email": extracted_email,
        "date": extracted_date,
        "time": extracted_time,
    }
