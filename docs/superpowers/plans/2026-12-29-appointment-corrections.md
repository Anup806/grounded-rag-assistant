# Appointment Booking Corrections Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route booking requests correctly and let a clear correction immediately after confirmation update the latest saved appointment without re-entering unchanged fields.

**Architecture:** Keep booking detection, field validation, and update decisions deterministic in Python. Use a one-shot Redis marker containing only the just-confirmed booking ID; update the matching latest SQL row for the same session, preserving all other values.

**Tech Stack:** Python, FastAPI, Redis, SQLAlchemy, pytest.

**Spec:** [2026-12-29-appointment-correction-design.md](../specs/2026-12-29-appointment-correction-design.md)

## Global Constraints

- “The session ID is the existing scope for chat and appointments.”
- “It is valid for one following user message; consume/close it if that message is not a recognized correction.”
- “The database row remains the authoritative source of unchanged fields.”
- “Interpret a year-only correction such as ‘No, my date is 2027’ against the just-confirmed date, keeping its month and day.”
- If a recognized correction is invalid, retain the one-turn context for the immediate answer to the clarification prompt; unrelated or refused turns consume it.
- “Do not change the separate one-hour expiry behavior for incomplete drafts.”
- Do not add an LLM call or a general-purpose memory/checkpoint system for booking.

## Review Focus

- A booking request containing “my name is” must not be mistaken for an appointment-status question; the real booking flow must retain its extracted name. Pin this in Task 1.
- A genuine question such as “Is my appointment confirmed?” must remain a status query. Pin this in Task 1.
- A year-only correction must retain the saved month/day and all uncorrected fields, and persist the changed date. Pin this in Task 2.
- An invalid resulting calendar date must not modify the row and must request a full valid date. Pin this in Task 2.
- A correction must not be accepted after the one-turn window or against a booking other than the latest row for this session. Pin this in Task 2.

---

### Task 1: Fix booking-versus-status routing

**Files:**
- Modify: `backend/app/services/booking.py`
- Test: `backend/tests/test_privacy.py`

**Interfaces:**
- Consumes: `is_appointment_status_query(message: str) -> bool`; `is_appointment_booking_request(message: str) -> bool`.
- Produces: status detection that distinguishes an actual status question from a booking request containing “is”.

- [ ] **Step 1: Add failing regression tests**

Add `test_booking_request_with_name_is_not_status_query`, asserting that
`"My name is Sarisma Bhujel, I want to book an appointment"` is a booking
request and not a status query. Add
`test_booking_request_with_name_routes_to_booking_and_retains_name`, which
posts that message through `/chat/message` with mocked Redis/SQL dependencies
and asserts that the response requests only email/date/time and pending state
contains the name. Add `test_appointment_status_question_still_matches`,
asserting that `"Is my appointment confirmed?"` remains a status query.

- [ ] **Step 2: Run the focused tests and verify the booking regression fails**

Run from `backend`:

```powershell
..\.venv\Scripts\python.exe -m pytest tests\test_privacy.py -k "booking_request_with_name or appointment_status_question" -q
```

Expected before implementation: the booking-request test fails because status
detection currently matches the “is” before “appointment”.

- [ ] **Step 3: Narrow status detection**

Change `_STATUS_QUERY` in `backend/app/services/booking.py` so the status cue is
grammatically tied to a status question about an appointment, rather than any
occurrence of `is` within 60 characters before `appointment`. Preserve all
three regression tests above.

- [ ] **Step 4: Run the focused tests**

Run the same pytest command. Expected: both tests pass.

### Task 2: Support a one-turn post-confirmation correction

**Files:**
- Modify: `backend/app/services/booking.py`
- Modify: `backend/app/services/booking_state.py`
- Modify: `backend/app/db/crud.py`
- Modify: `backend/app/api/conversation.py`
- Test: `backend/tests/test_privacy.py`

**Interfaces:**
- Consumes: the status-routing behavior from Task 1 and existing `Booking`/Redis patterns.
- Produces:
  - `save_recent_confirmation(session_id: str, booking_id: int) -> None`
  - `consume_recent_confirmation(session_id: str) -> int | None`
  - `extract_booking_corrections(message: str, current_booking: dict[str, str]) -> tuple[dict[str, str], bool]`, returning corrected fields and whether the message was recognized as a correction (including invalid year-only corrections).
  - `update_booking_fields(db: Session, booking: Booking, updates: dict[str, str]) -> Booking`

- [ ] **Step 1: Add failing post-confirmation behavior tests**

Add tests that exercise the `/chat/message` route with real in-memory booking
rows, the deterministic correction parser, and a fake Redis client installed
through `booking_state._get_redis`:

- `test_immediate_year_correction_updates_booking_and_preserves_other_fields`:
  after a confirmation marker for a saved `2026-01-28` booking, `"No, my date
  is 2027"` updates it to `2027-01-28`, preserves name/email/time, returns the
  updated booking, and does not ask for name or email.
- `test_invalid_year_correction_requests_full_date_then_updates`: a saved
  leap-day booking corrected to a non-leap year remains unchanged, asks for a
  full valid date, and accepts that immediate prompted reply.
- `test_non_correction_consumes_post_confirmation_window`: the next ordinary
  message consumes the marker; a later correction cannot edit that booking.
- `test_unsafe_next_turn_consumes_post_confirmation_window`: an input refused
  by the safety check consumes the marker; a later correction cannot edit
  that booking.
- `test_correction_marker_must_match_latest_session_booking`: a marker for an
  older booking cannot update it after a newer booking has been saved in the
  same session.

Stub external safety and RAG calls as the existing tests do; do not mock the
status predicate or correction parser in these regression cases.

- [ ] **Step 2: Run the new tests and verify they fail**

Run from `backend`:

```powershell
..\.venv\Scripts\python.exe -m pytest tests\test_privacy.py -k "immediate_year_correction or invalid_year_correction or post_confirmation_window or correction_marker_must_match" -q
```

Expected before implementation: correction handling and its state/CRUD helpers
are absent, so the new behavior is not met.

- [ ] **Step 3: Add one-shot confirmation state**

In `backend/app/services/booking_state.py`, store only the confirmed booking
ID under a separate session-scoped Redis key with a one-hour safety TTL. Use
Redis `GETDEL` in `consume_recent_confirmation` so the next request consumes
the marker atomically. Do not change the existing pending-draft key or TTL.

- [ ] **Step 4: Parse explicit corrections and year-only dates**

In `backend/app/services/booking.py`, implement
`extract_booking_corrections(message, current_booking)`. Recognize clearly
stated corrected fields; when the date value is only a four-digit year, use
the current saved ISO date's month/day and reject impossible dates (for
example, February 29 in a non-leap year). Do not reinterpret a year-only value
as a booking date outside this correction path.

- [ ] **Step 5: Add a scoped SQL update helper**

In `backend/app/db/crud.py`, implement `update_booking_fields` to apply only the
provided fields to the supplied `Booking`, commit, refresh, and return the
persisted row.

- [ ] **Step 6: Route the one immediate correction before RAG**

In `backend/app/api/conversation.py`, consume the one-shot marker on the next
message (including a non-correction or refused turn). For a recognized
correction, load the latest booking for the session and require its ID to
match the marker before updating. Return a clear response only after the SQL
update succeeds; for an invalid derived date, leave SQL unchanged and ask for
a full valid date while retaining the marker for the answer to that prompt.
When the message is not a correction, continue through the existing
cancellation, status, booking, or RAG paths unchanged. Save a new marker only
after a booking is successfully saved.

- [ ] **Step 7: Run the focused tests**

Run the Task 2 pytest command. Expected: all five post-confirmation checks
pass, with no external model or Redis service required.

### Task 3: Align booking documentation and verify the backend

**Files:**
- Modify: `README.md`
- Test: `backend/tests/test_privacy.py`

**Interfaces:**
- Consumes: completed routing and correction behavior from Tasks 1 and 2.
- Produces: README booking descriptions consistent with deterministic parsing and immediate post-confirmation corrections.

- [ ] **Step 1: Correct the README booking description**

Replace claims that the LLM extracts booking fields (including the overview
and key-design table) with the actual behavior: Python parses and validates
booking fields; the LLM is not the booking state/completeness authority.
Document that a clear correction in the next user turn can update the latest
confirmed appointment while preserving other fields, and that year-only
corrections retain its month/day.

- [ ] **Step 2: Run the full backend test suite**

Run from `backend`:

```powershell
..\.venv\Scripts\python.exe -m pytest tests -q
```

Expected: all backend tests pass, including the new routing, persistence, and
correction-window regressions.
