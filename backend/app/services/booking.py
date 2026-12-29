import re
from datetime import date, datetime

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
    r"\b(?:is|was|has)\s+(?:my\s+)?appointment\b"
    r"|\b(?:when|what\s+time)\b.{0,30}\b(?:is|was)\s+(?:my\s+)?appointment\b"
    r"|\bstatus\b.{0,30}\bappointment\b"
    r"|\bdid\s+i\s+(?:book|schedule)\s+(?:my\s+)?appointment\b"
    r"|\bappointment\b.{0,60}\b(?:booked|confirmed|scheduled|status)\b",
    re.IGNORECASE,
)
_EMAIL_MENTION = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_NAME_CUE = re.compile(r"\bmy\s+name\s+is\b|\bname\s*:|\bcontact\s+is\b", re.IGNORECASE)
_NAME_VALUE = re.compile(r"\b(?:my\s+name\s+is|name\s*:|contact\s+is)\s*([^,;\n]+)", re.IGNORECASE)
_YEAR_ONLY_DATE_CORRECTION = re.compile(
    r"\b(?:my\s+|appointment\s+)?date\s*(?:is|:)\s*(\d{4})\b",
    re.IGNORECASE,
)
_DATE_FIELD_CUE = re.compile(
    r"\b(?:my\s+|appointment\s+)?date\s*(?:is|:)\b",
    re.IGNORECASE,
)
_EMAIL_FIELD_CUE = re.compile(r"\b(?:my\s+)?email\s*(?:is|:)\b", re.IGNORECASE)
_TIME_FIELD_CUE = re.compile(
    r"\b(?:my\s+|appointment\s+)?time\s*(?:is|:)\b",
    re.IGNORECASE,
)
_DATE_MENTION = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\b",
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


def is_booking_cancellation(message: str) -> bool:
    return bool(re.search(r"\b(?:cancel|abandon|stop)\b.{0,35}\b(?:my\s+)?(?:booking|appointment|request)\b|\b(?:cancel|abandon)\s+(?:it|this)\b", message, re.I))


def _normalize_date(value: str) -> str | None:
    value = value.strip().rstrip(".,")
    value = re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1", value, flags=re.I)
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d/%m/%y", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%B %d", "%b %d", "%d %B", "%d %b"):
        try:
            parsed = datetime.strptime(value, fmt).date()
            if "%Y" not in fmt:
                parsed = parsed.replace(year=date.today().year)
            return parsed.isoformat()
        except ValueError:
            continue
    lowered = value.lower()
    today = date.today()
    if lowered == "today":
        return today.isoformat()
    if lowered == "tomorrow":
        from datetime import timedelta
        return (today + timedelta(days=1)).isoformat()
    weekday = re.fullmatch(r"(?:next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)", lowered)
    if weekday:
        from datetime import timedelta
        names = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
        delta = (names.index(weekday.group(1)) - today.weekday()) % 7 or 7
        return (today + timedelta(days=delta)).isoformat()
    return None


def _normalize_time(value: str) -> str | None:
    cleaned = value.strip().lower().replace(".", "")
    for fmt in ("%I:%M%p", "%I%p", "%H:%M"):
        try:
            return datetime.strptime(cleaned.replace(" ", ""), fmt).strftime("%H:%M")
        except ValueError:
            continue
    return None


def format_booking_date(value: str) -> str:
    """Format an ISO booking date for user-facing chat responses."""
    return date.fromisoformat(value).strftime("%d/%m/%Y")


def validate_booking_fields(fields: dict) -> dict[str, str | None]:
    name = fields.get("name")
    email = fields.get("email")
    normalized_name = re.sub(r"\s+", " ", name).strip() if isinstance(name, str) else None
    if normalized_name and (len(normalized_name) < 2 or re.search(r"\d|@", normalized_name)):
        normalized_name = None
    normalized_email = email.strip().lower() if isinstance(email, str) else None
    if normalized_email and not re.fullmatch(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", normalized_email, re.I):
        normalized_email = None
    return {
        "name": normalized_name,
        "email": normalized_email,
        "date": _normalize_date(fields.get("date")) if fields.get("date") else None,
        "time": _normalize_time(fields.get("time")) if fields.get("time") else None,
    }


def contains_booking_detail(message: str) -> bool:
    """Recognize a clearly labeled name or email sent as a booking detail."""
    return bool(
        _BOOKING_DETAIL.search(message)
        or re.search(r"\b(?:my\s+name\s+is|contact\s+is|name\s*:|email\s*:|date\s*:|time\s*:|date\s+of\s+(?:the\s+)?appointment\s+is|at\s+)\b", message, re.I)
        or _DATE_MENTION.search(message)
        or _CLOCK_TIME_MENTION.search(message)
    )


def is_booking_reply(message: str, missing_fields: set[str]) -> bool:
    """Accept explicit slot cues and concise standalone values for missing slots."""
    if _NAME_VALUE.search(message):
        return True
    stripped = message.strip()
    if re.match(r"^(?:my\s+)?(?:email|contact)\s*(?:is|:)", stripped, re.I):
        return True
    email_value = _EMAIL_MENTION.search(stripped)
    if email_value and (stripped == email_value.group(0) or re.search(r"\b(?:email|contact)\b.{0,20}\b(?:is|:)", stripped, re.I)):
        return True
    if "date" in missing_fields and (
        re.match(r"^(?:date(?:\s+of\s+(?:my\s+)?appointment)?|appointment\s+date)\s*(?:is|:)", stripped, re.I)
        or bool(_DATE_MENTION.fullmatch(stripped))
        or stripped.lower() in {"today", "tomorrow"}
        or bool(re.fullmatch(r"(?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)", stripped, re.I))
    ):
        return True
    if "time" in missing_fields and (
        re.match(r"^(?:appointment\s+)?time\b", stripped, re.I)
        or bool(_CLOCK_TIME_MENTION.fullmatch(stripped))
        or bool(re.fullmatch(r"at\s+(?:[0-2]?\d(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)|[01]?\d:[0-5]\d)", stripped, re.I))
        or stripped.lower() in {"noon", "midnight"}
    ):
        return True
    if "name" in missing_fields and bool(re.fullmatch(r"[A-Z][a-z]+(?:[ '-][A-Z][a-z]+){0,3}", stripped)):
        return True
    return False


def extract_booking_fields(
    user_message: str,
    missing_fields: set[str] | None = None,
    *,
    allow_unlabeled_name: bool = False,
) -> dict[str, str | None]:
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
    fields: dict[str, str | None] = {"name": None, "email": None, "date": None, "time": None}
    name_match = _NAME_VALUE.search(user_message)
    if name_match:
        fields["name"] = re.split(r"\b(?:email|date|time|appointment)\b", name_match.group(1), maxsplit=1, flags=re.I)[0].strip(" .")
    email_match = _EMAIL_MENTION.search(user_message)
    if email_match:
        fields["email"] = email_match.group(0)
    date_match = _DATE_MENTION.search(user_message)
    if date_match:
        fields["date"] = date_match.group(0)
    elif re.search(r"\b(?:today|tomorrow)\b", user_message, re.I):
        fields["date"] = re.search(r"\b(?:today|tomorrow)\b", user_message, re.I).group(0)
    elif re.search(r"\b(?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", user_message, re.I):
        fields["date"] = re.search(r"\b(?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", user_message, re.I).group(0)
    time_match = _CLOCK_TIME_MENTION.search(user_message)
    if time_match:
        fields["time"] = time_match.group(0)
    elif missing_fields and "time" in missing_fields:
        natural_time = re.search(r"\b(?:at\s+)?(?:noon|midnight)\b", user_message, re.I)
        if natural_time:
            fields["time"] = "12:00 PM" if natural_time.group(0).lower().strip() == "noon" else "12:00 AM"
    if (
        not fields["name"]
        and allow_unlabeled_name
        and missing_fields
        and "name" in missing_fields
        and not any(fields[field] for field in ("email", "date", "time"))
        and len(user_message.split()) <= 5
        and not re.search(
            r"[?@]|\b(?:what|why|how|summarize|explain|cancel|status|email|date|time|"
            r"appointment|contact|today|tomorrow|noon|midnight)\b",
            user_message,
            re.I,
        )
    ):
        fields["name"] = user_message.strip(" .")
    return validate_booking_fields(fields)


def extract_booking_corrections(
    message: str,
    current_booking: dict[str, str],
) -> tuple[dict[str, str], bool]:
    """Extract explicit corrections without treating unrelated text as an edit."""
    corrections: dict[str, str] = {}
    recognized = False
    stripped = message.strip()

    name_match = _NAME_VALUE.search(message)
    if name_match:
        recognized = True
        raw_name = re.split(
            r"\b(?:email|date|time|appointment)\b",
            name_match.group(1),
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip(" .")
        name = validate_booking_fields({"name": raw_name})["name"]
        if name:
            corrections["name"] = name

    email_match = _EMAIL_MENTION.search(message)
    if _EMAIL_FIELD_CUE.search(message) or (
        email_match and stripped == email_match.group(0)
    ):
        recognized = True
        if email_match:
            email = validate_booking_fields({"email": email_match.group(0)})["email"]
            if email:
                corrections["email"] = email

    time_match = _CLOCK_TIME_MENTION.search(message)
    if _TIME_FIELD_CUE.search(message) or (
        time_match and stripped == time_match.group(0)
    ):
        recognized = True
        if time_match:
            time = _normalize_time(time_match.group(0))
            if time:
                corrections["time"] = time

    year_match = _YEAR_ONLY_DATE_CORRECTION.search(message)
    date_match = _DATE_MENTION.search(message)
    if year_match:
        recognized = True
        try:
            current_date = date.fromisoformat(current_booking["date"])
            corrected_date = current_date.replace(year=int(year_match.group(1)))
        except (KeyError, ValueError):
            corrected_date = None
        if corrected_date:
            corrections["date"] = corrected_date.isoformat()
    elif _DATE_FIELD_CUE.search(message) or (
        date_match and stripped == date_match.group(0)
    ):
        recognized = True
        if date_match:
            normalized_date = _normalize_date(date_match.group(0))
            if normalized_date:
                corrections["date"] = normalized_date

    return corrections, recognized
