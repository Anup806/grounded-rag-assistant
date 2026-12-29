# Clear Chat Design

## Intent

Let a user erase the current session's chat transcript without switching sessions, so the chat can restart cleanly.

## Goals

- Add a distinct **Clear chat** action and delete that session's stored and displayed messages.
- Keep the session ID, uploaded documents, and already saved appointments.
- Cancel any unfinished appointment draft and its one-shot correction context.
- Report a clear failure if the server cannot clear the session; do not make the UI look cleared on failure.

## Non-goals and constraints

- Keep **New conversation** as a separate action that starts a different session.
- Do not delete uploaded documents or saved appointments.
- Use the existing session-ID scope for the chat history endpoint; do not introduce a new authentication model.

## Approaches

- **Clear in place (selected):** add a chat-session delete endpoint and call it from the new UI action. This removes server history and associated unfinished booking state while preserving the session and its other data.
- **Start a new session:** does not erase the old session's stored history and changes which session-scoped documents are available.
- **Clear only in the browser:** old messages return when history is loaded again, so this does not clear the session.

## Design calls

- After the delete succeeds, clear the visible transcript and keep using the same session ID.
- Ignore any history request already in flight so it cannot restore deleted messages.
- Leave saved appointments and uploaded documents intact.
- If deletion fails, retain the visible transcript and show the error.
- The builder chooses the smallest existing UI/API/service pattern and adds focused regression tests for the endpoint and its effects.
