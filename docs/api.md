# API reference

The FastAPI service exposes interactive OpenAPI documentation at `/docs`. All endpoints except `/admin/*` are unauthenticated. The session UUID is an anonymous bearer capability, not an account credential.

## Health

### `GET /`

Returns a basic running status and endpoint names. This is not a dependency/readiness check: it does not verify Groq, Redis, Qdrant, or the SQL database.

## Anonymous sessions

### `POST /session`

Required header:

```text
Idempotency-Key: <client-generated UUID v4>
```

Returns a server-generated UUID v4. Redis caches the key-to-session mapping for 24 hours, so retrying initialization with the same key returns the same session ID. The frontend keeps the session ID in `localStorage`.

## Document ingestion

### `POST /ingest/upload`

Multipart form fields:

| Field | Required | Values |
| --- | --- | --- |
| `file` | Yes | File with a `.pdf` or `.txt` extension |
| `strategy` | Yes | `fixed` or `sentence` |
| `session_id` | Yes | UUID v4 returned by `/session` |

Example in PowerShell:

```powershell
curl.exe -X POST "http://localhost:8000/ingest/upload" `
  -F "file=@C:\path\to\document.pdf" `
  -F "strategy=sentence" `
  -F "session_id=YOUR-UUID-V4"
```

The fixed strategy uses 500 characters with 50 characters of overlap. The sentence strategy groups five NLTK-tokenized sentences. PDF text is extracted with PyMuPDF; TXT files are read as UTF-8. The uploaded file is used temporarily and removed after processing.

Success returns `document_id`, original `filename`, selected strategy, and chunk count. Invalid session IDs, extensions, or strategies return HTTP 400; files with no extractable text return HTTP 422; an unavailable Qdrant service returns HTTP 503.

There is no application-level upload-size limit in the route.

## Chat and bookings

### `POST /chat/message`

Request:

```json
{
  "session_id": "YOUR-UUID-V4",
  "message": "What is the refund policy?"
}
```

Response fields:

```json
{
  "session_id": "YOUR-UUID-V4",
  "response": "The answer text.",
  "booking": null,
  "sources": [
    {
      "filename": "policy.pdf",
      "snippet": "A short preview of a retrieved chunk.",
      "score": 0.812
    }
  ]
}
```

`booking` is populated when a booking is saved; `sources` is empty for booking turns and safety refusals. For RAG turns, source entries are grouped by filename and ordered by their best retrieval score. The score is the Qdrant similarity score; it is not a factuality score.

Unsafe input is rejected before retrieval or booking. Appointment requests are handled by Python field parsing and validation. The flow stores incomplete fields in Redis, saves complete bookings to SQL, and answers booking status from saved rows. It does not send email.

### `GET /chat/history/{session_id}`

Returns all Redis messages for a session. Conversation history has a sliding 24-hour TTL and stores only `role` and `content`.

### `GET /chat/bookings/{session_id}`

Returns the latest saved booking for the session, or `{"booking": null}`. The response omits the email address.

## Administration

All `/admin/*` routes require the `X-Admin-API-Key` header. The key must be configured as `ADMIN_API_KEY` in the backend environment. If the setting is empty, the routes fail closed.

| Method and path | Purpose |
| --- | --- |
| `GET /admin/sessions` | List stored chat histories and session IDs |
| `DELETE /admin/sessions/{session_id}` | Delete one session's chat history |
| `GET /admin/bookings` | List saved bookings, including contact and session data |
| `DELETE /admin/bookings/{booking_id}` | Delete one booking |

Admin routes do not manage document metadata or Qdrant vectors.
