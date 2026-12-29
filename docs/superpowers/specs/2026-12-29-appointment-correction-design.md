# Appointment Booking and Correction Design

## Intent

Prevent the assistant from discarding booking details already supplied and
asking for them again. A user should be able to correct a just-confirmed
appointment without re-entering unchanged fields.

## Goals

- Route a booking request that includes “my name is …” to booking, not to the
  appointment-status response.
- Let a clear correction in the next user turn after a booking confirmation
  update that session's latest saved appointment and preserve unchanged fields.
- Interpret a year-only correction such as “No, my date is 2027” against the
  just-confirmed date, keeping its month and day (for example, January 28 ->
  January 28, 2027); reject invalid resulting dates and ask for a full date.
- Respond with the corrected saved appointment and do not ask again for its
  existing name or email.
- If a recognized correction is invalid, ask for a valid value and keep the
  correction context for the user's immediate answer to that clarification.
- Add regression tests for the actual routing and correction behavior, and
  align booking documentation with deterministic field parsing.

## Non-goals and anti-goals

- No general-purpose long-term user profile or model checkpoint/memory system.
- No editing an older appointment after another user turn has intervened.
- Do not allow the LLM to decide which database record to update or claim a
  booking was changed without a successful database update.
- Do not change the separate one-hour expiry behavior for incomplete drafts.

## Constraints

- The session ID is the existing scope for chat and appointments.
- Conversation history is retained in Redis for 24 hours; incomplete booking
  slots are separately held in Redis for one hour.
- Booking field parsing and completeness decisions are deterministic Python
  logic. RAG history is limited to the last three turns and is not the source
  of truth for booking fields.
- Saved bookings are stored in SQL; a correction must update the persisted
  latest booking, not only the chat transcript.

## Approaches

1. **Contextual immediate correction (chosen):** recognize a clear correction
   only on the next user turn after this app confirms a saved booking. Update
   the latest booking for that session, retain all unchanged fields, and
   confirm only after persistence succeeds. This supports the reported
   correction naturally while tightly limiting accidental edits.
2. **Explicit edit command:** require “change/reschedule my appointment” before
   accepting edits. This is more explicit but adds friction to the exact
   correction exchange in the report.
3. **New booking only:** treat a correction as an unrelated message and require
   the user to start a new booking. This avoids editing existing rows but
   repeats details and fails the stated goal.

## Design and remaining implementation calls

- Narrow appointment-status detection so ordinary “my name is …, I want to
  book an appointment” wording cannot take the status-query branch. Preserve
  genuine status questions.
- Record a short-lived, session-scoped indication that a booking was just
  confirmed. It is valid for one following user message; consume/close it if
  that message is not a recognized correction. If a recognized correction is
  invalid and the assistant asks for clarification, retain the context for
  the immediate clarification reply. The database row remains the
  authoritative source of unchanged fields.
- Recognize explicitly corrected fields, including a year-only correction
  relative to the just-confirmed date. Validate the resulting date, update the
  latest booking row for the same session, and return a clear confirmation.
- Keep ordinary RAG, booking status questions, and incomplete booking drafts
  on their existing paths.
- Add regression tests that exercise the real status/booking predicates and
  the post-save update path. Update the README's inaccurate statement that the
  LLM extracts booking fields.

The one-turn correction window and month/day preservation for year-only
corrections are implementation calls selected to make “immediate” precise and
avoid unexpectedly changing an older appointment. The clarification reply
continues an explicitly initiated correction; an unrelated or refused user
turn still closes the window. No application code is included in this design
approval.
