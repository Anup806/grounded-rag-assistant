# Grounded RAG Assistant

![License](https://img.shields.io/badge/license-MIT-green)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![Node](https://img.shields.io/badge/node-18%2B-brightgreen)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688)
![React](https://img.shields.io/badge/React-18-61DAFB)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)

A full-stack Retrieval-Augmented Generation (RAG) assistant for uploading documents, asking grounded questions, and managing appointment requests. The React frontend connects to a FastAPI backend that extracts and chunks PDF/TXT content, stores session-scoped embeddings in Qdrant, retrieves relevant passages, and generates answers through Groq. Redis provides conversation memory and pending booking state; SQLAlchemy persists document metadata and appointments in SQLite or PostgreSQL.

## What the project can do

- Accept PDF and TXT uploads, extract their text, and split it using fixed-size or sentence-based chunking.
- Generate 384-dimensional BGE-small embeddings locally with FastEmbed and store document chunks in Qdrant.
- Answer user questions with a custom RAG pipeline: embed the query, retrieve matching chunks, include recent Redis conversation history, call the configured Groq model, and return source filenames, snippets, and similarity scores when the answer is grounded in retrieved content.
- Keep documents and retrieval scoped to an anonymous browser conversation session. A session ID is created by the backend, retained by the frontend across refreshes, and used to filter retrieval. This is session isolation, not account authentication.
- Retain recent conversation history in Redis and support starting a new conversation.
- Screen incoming messages for prompt attacks and unsafe content, and check generated answers before returning them.
- Collect appointment details across turns, validate and merge them, save complete appointments, report appointment status, and allow cancellation of an incomplete booking. The app stores appointments but does not send confirmation emails.
- Display upload progress, backend connection status, chat answers and citations, and session appointment details in the React UI.
- Expose protected administrator endpoints to review and delete individual chat histories and appointments.
- Expire uploaded document metadata and Qdrant chunks after 24 hours when the documented cleanup command is run by a configured scheduler. The app does not run that scheduler itself.
- Run locally with Docker Compose or deploy the frontend and backend as separate services with configured environment variables.

## Demo

[Watch the demo](https://youtu.be/_uKX9vYBv1w)

## Architecture

```mermaid
flowchart LR
    UI[React + Vite] -->|session, upload, chat| API[FastAPI]
    API -->|initialize session| REDIS[(Redis)]
    API -->|PDF/TXT extraction and chunking| EMBED[FastEmbed on CPU]
    EMBED --> QDRANT[(Qdrant)]
    API -->|session-filtered search| QDRANT
    API -->|chat history and pending booking| REDIS
    API -->|document metadata and saved bookings| SQL[(SQLite or PostgreSQL)]
    API -->|input checks, answer generation, response checks| GROQ[Groq API]
    API -->|JSON and citations| UI
```

## Key design decisions

| Decision | Trade-off |
| --- | --- |
| BGE-small embeddings run locally through FastEmbed. | No embedding-provider call, but CPU inference adds ingestion and query work; the model currently used is English-focused. |
| Qdrant filters retrieval by the anonymous session ID. | Keeps vectors separated by session, but the ID is a bearer capability, not an authenticated identity. |
| Redis holds chat history and partial booking fields. | Simple state across requests; chat history expires after 24 hours of inactivity and pending booking state after one hour. |
| Chunking is either 500-character windows with 50-character overlap or groups of five sentences. | Easy to inspect and configure per upload, but fixed windows can split semantic units and neither strategy is measured against a retrieval benchmark. |
| Booking fields are parsed and validated deterministically in Python. | No LLM decides which fields are present or whether a booking is complete; parsing is English-oriented. A clear correction immediately after confirmation can update the latest appointment, while a year-only date correction keeps its saved month and day. |

## Quick start (PowerShell)

Requirements: Python 3.11+, Node.js/npm, Docker Desktop, and a Groq API key.

```powershell
git clone https://github.com/Anup806/grounded-rag-assistant.git
Set-Location grounded-rag-assistant

Copy-Item .env.example .env
# Edit .env and set GROQ_API_KEY.

py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
docker compose up -d qdrant redis
docker ps

Set-Location backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

The backend is available at `http://localhost:8000`; interactive API documentation is at `http://localhost:8000/docs`.

In a second PowerShell window opened at the repository root:

```powershell
Set-Location frontend
Copy-Item .env.example .env
npm ci
npm run dev
```

Open `http://localhost:5173`. See [docs/deployment.md](docs/deployment.md) for the full Compose setup, environment settings, and operational caveats. See [docs/api.md](docs/api.md) for request and response details.

To stop the local backend and frontend, press `Ctrl+C` in their terminals. Then, from the repository root, stop the Qdrant and Redis containers:

```powershell
docker compose down
```

## API summary

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Basic service status |
| `POST /session` | Create or retry an anonymous session using an `Idempotency-Key` UUID v4 |
| `POST /ingest/upload` | Upload and index a PDF or TXT file for a session |
| `POST /chat/message` | Chat about session documents or continue an appointment flow |
| `GET /chat/history/{session_id}` | Read the session's Redis conversation history |
| `GET /chat/bookings/{session_id}` | Read the latest saved booking for a session |
| `/admin/sessions`, `/admin/bookings` | List or delete records with the backend admin key |

## Session, API, and deployment details

#### `POST /chat/message`

```
{ "session_id": "active-session-id", "message": "What is the refund policy?" }
```

When no saved session exists, the frontend calls `POST /session` for an opaque UUID v4 before showing chat or upload controls. The browser stores that ID in localStorage. Refreshes retain it; **New conversation** requests another ID. This is an anonymous browser/conversation session, not a verified user identity. The ID is a bearer capability: anyone who obtains it may access that session's data. There is no login, and the server cannot verify whether sessions belong to different people. Do not treat a display name or filename as ownership proof.

The backend logs session creation with the full ID only when `ENVIRONMENT=development` or `LOG_SESSION_IDS=true`; otherwise it logs `[redacted]`. Local `.env.example` sets development mode for local testing. Keep production at `ENVIRONMENT=production` and `LOG_SESSION_IDS=false`. Enable the opt-in only in a trusted local environment because the ID grants access. Message contents, appointment details, and personal data are not logged. The browser retains an initialization idempotency key until success; Redis caches that mapping for 24 hours so a retried request returns the same ID. Redis is already required for chat memory and pending bookings.

Each upload requires that session ID. Document metadata and every Qdrant chunk carry it, and retrieval always applies an exact session filter. A session can retrieve all of its own documents; an empty session gets no chunks. Appointment lookup is scoped the same way. localStorage is readable by JavaScript running on the page, so this design is not a substitute for authenticated accounts.

The Python booking parser extracts and validates details explicitly present in the current message; it does not use the LLM or replay chat history to decide which fields were provided. When all required fields are present, the application saves the appointment. A clear correction immediately after confirmation updates the latest saved appointment while preserving unchanged fields. For a year-only date correction, the saved month and day are retained; if that would produce an invalid date, the assistant asks for a full valid date before applying the change.

Every message is screened before booking or retrieval. Prompt Guard checks for prompt attacks, then a safety classifier checks for requests to expose hidden instructions, secrets, personal data, model/provider identity, or dangerous instructions. RAG answers are safety-checked before they and their citations are returned. Unsafe content, or a failed safety check, returns `Sorry, I cannot help with that request.` with no sources. Set `GROQ_GUARD_MODEL` to select the Prompt Guard model; it defaults to `meta-llama/llama-prompt-guard-2-86m`.

```
{
  "session_id": "abc-123-...",
  "response": "The refund policy states that...",
  "booking": null,
  "sources": [
    { "filename": "refund_policy.pdf", "snippet": "Refunds are issued within 14 days of purchase, provided…", "score": 0.812 },
    { "filename": "terms.docx", "snippet": "All monetary refunds are processed via the original payment method…", "score": 0.734 }
  ]
}
```

`sources` is always present, but it's only ever populated on a genuine retrieval answer:

- **Booking-flow turns** (collecting fields or confirming a booking) always return `sources: []` — a booking confirmation isn't grounded in a document, so it shouldn't claim to be.
- **The "I don't have information about that in the uploaded documents" fallback** also returns `sources: []`, even though chunks were retrieved. Citing chunks the model explicitly said it couldn't answer from would misrepresent "I don't know" as a grounded answer.
- Each entry is deduplicated to one per source file — the file's highest-scoring chunk — and sorted by score descending.
- Sources are **not** persisted to Redis history. `memory.py` only stores `role`/`content` per turn, so refreshing the page loses the citation chips on older messages even though the reply text remains.

#### `GET /chat/history/{session_id}`

Full conversation history for a session, from Redis.

#### `GET /chat/bookings/{session_id}`

Returns only the latest appointment for that session. The session ID is the bearer capability.

#### Admin API

Set a long random `ADMIN_API_KEY` only in the backend environment (Render secret or server `.env`). Admin routes fail closed if it is absent. Send it using `X-Admin-API-Key`; never put it in frontend code or browser storage. Listing endpoints do not need a session ID:

```sh
curl -H "X-Admin-API-Key: $ADMIN_API_KEY" https://your-backend.example/admin/sessions
curl -X DELETE -H "X-Admin-API-Key: $ADMIN_API_KEY" https://your-backend.example/admin/sessions/SESSION_ID
curl -H "X-Admin-API-Key: $ADMIN_API_KEY" https://your-backend.example/admin/bookings
curl -X DELETE -H "X-Admin-API-Key: $ADMIN_API_KEY" https://your-backend.example/admin/bookings/BOOKING_ID
```

`GET /admin/sessions` returns each stored chat history with its session ID. `DELETE /admin/sessions/{session_id}` deletes only that session's Redis chat history. `GET /admin/bookings` returns appointments with their booking and session IDs; `DELETE /admin/bookings/{booking_id}` deletes exactly one appointment. These administrator endpoints are grouped under the `Admin` OpenAPI tag and require only the admin key for listing; a target ID is required when deleting one item. Appointments do not expire automatically.

An anonymous session ID is a random, opaque conversation identifier used to isolate a browser's uploaded documents, retrieved vectors, Redis history, and appointment lookup. It is not an account ID or verified identity. It is a bearer capability, so anyone who obtains it can access that session's user-facing data; administrator routes use the separate `ADMIN_API_KEY` instead.

### Document retention and deployment

Documents expire 24 hours after their upload timestamp. Cleanup removes Qdrant chunks and database metadata; uploaded source files are temporary and removed after ingestion, so no source file is retained. `python -m app.services.cleanup` runs one idempotent cleanup pass. The application does **not** run a scheduler itself. Configure a recurring Render Cron Job (for example, hourly) using the same backend image, database URL, Qdrant URL/key, and collection settings, with command `python -m app.services.cleanup`. Until that job is configured and succeeds, automatic expiration is not active. Verify by checking metadata and Qdrant points before and after the cleanup pass; verify that a recent document and all bookings remain.

On first startup after deploying this version, the backend adds `documents.session_id` to an existing SQL table and labels old metadata with an empty owner. Legacy metadata is inaccessible to session retrieval. If Qdrant contains points without session ownership, startup recreates the configured collection and purges those vectors; back up first if that legacy content is needed. The migration does not delete appointment rows.

---
<!--
## Known Issues (Resolved)

### Multi-turn booking state

During testing, the appointment-booking flow worked well when a user provided all required details in one message but it could fail when those details arrived across multiple turns. For example, if the user gave their name first and their email/date/time later, the assistant could still ask for fields that had already been provided.

The earlier root cause was routing every message through booking extraction whenever a Redis draft existed. Now an incomplete draft alone does not capture a turn: only a new booking request or a recognizable value for a missing field enters the booking flow. Deterministic parsing handles current-message name, email, date and time values; application code validates and normalizes values, merges valid corrections, and decides when to save. Status questions are answered from that session's saved appointment without discarding its draft. A correction immediately after confirmation updates the latest appointment without asking again for unchanged details. Say “cancel my booking” to explicitly abandon a draft. Pending state stays in Redis per session with its existing one-hour TTL. A completed valid appointment is saved once and the draft is cleared.
-->
---

## Chunking Strategies

| Strategy   | How it works                                               | Best for                      |
| ---------- | ---------------------------------------------------------- | ----------------------------- |
| `fixed`    | 500-character chunks with 50-character overlap             | Long uniform text, reports    |
| `sentence` | Groups 5 sentences per chunk using NLTK sentence tokenizer | Articles, conversational text |

---

## Project Structure

```
project-root/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, startup tasks, router registration
│   │   ├── api/
│   │   │   ├── ingestion.py         # POST /ingest/upload
│   │   │   └── conversation.py      # /chat/* endpoints
│   │   ├── services/
│   │   │   ├── extractor.py         # PDF/TXT text extraction (PyMuPDF)
│   │   │   ├── chunker.py           # Fixed-size and sentence-based chunking
│   │   │   ├── embedder.py          # FastEmbed BGE embeddings
│   │   │   ├── vector_store.py      # Qdrant store and search
│   │   │   ├── memory.py            # Redis chat history manager
│   │   │   ├── rag.py               # Custom RAG pipeline
│   │   │   ├── booking_state.py     # Booking flow state tracking
│   │   │   └── booking.py           # Deterministic booking detection, parsing, and validation
│   │   ├── db/
│   │   │   ├── database.py          # SQLite/PostgreSQL engine and session factory
│   │   │   ├── models.py            # Document and Booking tables
│   │   │   └── crud.py              # Read/write functions
│   │   └── core/
│   │       └── config.py            # Settings loaded from .env
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/
│   │   │   └── client.js            # Fetch/XHR wrapper for all backend endpoints
│   │   ├── hooks/
│   │   │   └── useSession.js        # Persists session_id in localStorage
│   │   ├── components/
│   │   │   ├── ChatPanel.jsx
│   │   │   ├── UploadPanel.jsx
│   │   │   ├── BookingsPanel.jsx
│   │   │   └── ConnectionStatus.jsx
│   │   ├── App.jsx
│   │   ├── main.jsx
│   │   └── styles.css
│   ├── index.html
│   ├── vite.config.js
│   ├── package.json
│   ├── Dockerfile
│   └── .env.example
├── uploads/                          # Temp storage during ingestion (files are deleted after processing)
├── .env.example
├── .gitignore
├── docker-compose.yml
└── README.md
```

---

## Running Everything with Docker Compose

```
docker compose up -d --build
```

This builds and starts all four services: `qdrant`, `redis`, `backend` (port 8000), and `frontend` (nginx, port 3000). The frontend's `VITE_API_BASE_URL` is baked in at image build time — pass a different value with `--build-arg VITE_API_BASE_URL=...` if the API won't be reachable at `localhost:8000` from the browser.

```
docker compose down        # stop everything
docker compose down -v     # also wipe Qdrant vectors and Redis sessions
```

---
## Known limitations

- **Retrieved text is not safely isolated from system instructions.** Chunks are appended to the RAG system message without a strong untrusted-data boundary. In a live test using synthetic retrieved text, an injected note made the model claim an appointment was confirmed and an email was sent; the response safety classifier allowed the claim. Do not treat the guardrails as a security boundary.
- **Retrieval has no relevance threshold.** The default asks Qdrant for up to five chunks. The response lists the highest-scoring chunk preview for every retrieved file, not citations verified against individual answer claims. A text suffix controls whether citations are omitted, but the RAG prompt does not instruct the model to produce that suffix.
- **Sessions are anonymous bearer capabilities.** There is no user login or ownership verification. Anyone with a session ID can access that session's chat and booking endpoints.
- **Groq is on the request path.** Typical RAG messages use two safety-classification calls, one answer-generation call, and one response-classification call. User messages and retrieved content are sent to the configured provider.
- **Persistence is uneven.** Chat history is retained in Redis with a sliding 24-hour TTL; partial bookings expire after one hour; saved bookings do not expire. Document metadata and vectors are eligible for cleanup after 24 hours, but cleanup is a separate command and is not scheduled by the app. The uploaded file is temporary and is removed after ingestion.
- **No retrieval or guardrail evaluation suite is included.** The repository has focused backend and frontend tests, but no benchmark dataset, automated CI workflow, or production metrics/tracing configuration.
- **Citations are not restored with chat history.** Redis stores only message roles and content, so citation chips are unavailable after a page reload.
- **Some environment knobs are not connected to runtime code.** `EMBEDDING_MODEL`, `CHUNK_SIZE`, and `CHUNK_OVERLAP` are present in settings, but embedding uses a hard-coded model and ingestion calls the chunker with its defaults.

## License

MIT. See [LICENSE](LICENSE).
