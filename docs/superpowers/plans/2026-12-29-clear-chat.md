# Clear Chat Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Clear chat action that deletes the current session's transcript and unfinished booking state without changing the session ID or deleting uploaded documents and saved appointments.

**Architecture:** Add a `DELETE /chat/history/{session_id}` route that clears Redis chat history and both Redis booking-context keys. Add a matching frontend API call and a separate ChatPanel action; keep New conversation unchanged and only clear local UI after the delete succeeds.

**Tech Stack:** FastAPI, Redis, pytest, React, Vite.

**Spec:** `docs/superpowers/specs/2026-12-29-clear-chat-design.md`

## Global Constraints

- Keep the session ID, uploaded documents, and already saved appointments.
- Cancel any unfinished appointment draft and its one-shot correction context.
- Keep **New conversation** as a separate action that starts a different session.
- If deletion fails, retain the visible transcript and show the error.
- Use the existing session-ID scope for the chat history endpoint; do not introduce a new authentication model.

## Review Focus

- A session with pending booking state but no history must still have its draft cancelled: cover in `test_clear_chat_clears_booking_state_when_history_is_missing`.
- Another session's transcript and booking state must remain untouched: assert in `test_clear_chat_deletes_only_the_requested_session`.
- A saved appointment must survive clearing: assert in `test_clear_chat_deletes_only_the_requested_session`.
- The one-shot correction marker must be removed with the pending draft: assert in `test_clear_chat_deletes_only_the_requested_session`.
- A Redis history-delete failure must not look successful: cover in `test_clear_chat_reports_history_delete_failure`.
- A delayed history response must not restore messages after a successful clear: verify with a delayed-GET browser race check.

---

### Task 1: Clear a chat session in place

**Files:**
- Modify: `backend/app/services/booking_state.py`
- Modify: `backend/app/api/conversation.py`
- Modify: `backend/tests/test_privacy.py`
- Modify: `frontend/src/api/client.js`
- Modify: `frontend/src/components/ChatPanel.jsx`

**Interfaces:**
- Consumes: `memory.clear_history(session_id: str) -> int`, existing `booking_state` Redis helpers, and the existing `getHistory` API pattern.
- Produces: `booking_state.clear_booking_state(session_id: str) -> None`, `DELETE /chat/history/{session_id}` returning `session_id`, `deleted`, and `message`, and `clearHistory(sessionId)` in the frontend API client.

- [ ] **Step 1: Write failing backend route tests**

Add these tests to `backend/tests/test_privacy.py`:

```python
def test_clear_chat_deletes_only_the_requested_session():
    # Seed two sessions' histories, pending bookings, and correction markers,
    # plus a saved appointment for the session being cleared.
    # DELETE /chat/history/{session_id} returns 200 with deleted=true.
    # The requested session has no history, pending booking, or correction marker.
    # The other session's history and booking state remain; the saved appointment remains.

def test_clear_chat_clears_booking_state_when_history_is_missing():
    # Seed pending booking and correction state without a chat history key.
    # DELETE /chat/history/{session_id} returns 200 with deleted=false.
    # Both booking-state keys are gone and GET /chat/history/{session_id} is empty.

def test_clear_chat_reports_history_delete_failure():
    # Make clear_history raise and use TestClient(raise_server_exceptions=False).
    # Assert DELETE /chat/history/{session_id} returns HTTP 500, not a success
    # response, and the pending booking state remains untouched.
```

- [ ] **Step 2: Run the tests and verify the missing route fails**

Run from `backend`: `python -m pytest tests/test_privacy.py -k clear_chat -q`

Expected: all three tests fail because `DELETE /chat/history/{session_id}` is not implemented (the existing GET route does not accept DELETE).

- [ ] **Step 3: Implement the booking-state clear helper and chat delete route**

In `booking_state.py`, implement `clear_booking_state(session_id: str) -> None` to delete both `_key(session_id)` and `_recent_confirmation_key(session_id)`. In `conversation.py`, import `clear_history` and `clear_booking_state`, then add `DELETE /history/{session_id}`. Clear history first, clear booking state, and return the session ID, whether a history key existed, and a message that both chat history and unfinished booking state were cleared. Do not catch Redis errors or touch saved bookings or uploaded documents.

- [ ] **Step 4: Run the backend regression tests**

Run from `backend`: `python -m pytest tests/test_privacy.py -k clear_chat -q`

Expected: all three `clear_chat` tests pass, including the no-history and Redis-error cases.

- [ ] **Step 5: Add the frontend API call and button**

Add `clearHistory(sessionId)` to `frontend/src/api/client.js`, issuing `DELETE /chat/history/{sessionId}` through `handleResponse`. In `ChatPanel.jsx`, keep the existing New conversation action separate and add a Clear chat action that calls `clearHistory` for the current `sessionId`. Clear messages and the local booking banner only after success; on error retain them and show the error. Prevent sending and clearing concurrently by disabling the relevant controls while either operation is active.

Ignore any history response that was started before a successful clear, so it cannot repopulate the deleted transcript.

- [ ] **Step 6: Run project verification**

Run from `backend`: `python -m pytest -q`

Expected: all backend tests pass.

Run from `frontend`: `npm test` and `npm run build`

Expected: the frontend test command and production build complete successfully.

- [ ] **Step 7: Commit the focused implementation**

```bash
git add backend/app/services/booking_state.py backend/app/api/conversation.py backend/tests/test_privacy.py frontend/src/api/client.js frontend/src/components/ChatPanel.jsx docs/superpowers/specs/2026-12-29-clear-chat-design.md docs/superpowers/plans/2026-12-29-clear-chat.md
git commit -m "Add in-place chat history clearing" -m "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"
```
