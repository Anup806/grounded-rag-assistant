# Grounded Rag Assistant with Two REST APIs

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

## Resume bullet points

- Built a full-stack document Q&A application using React, FastAPI, Qdrant, Redis, SQLAlchemy, FastEmbed, and Groq, supporting PDF/TXT ingestion and grounded conversational answers with source citations.
- Implemented an end-to-end RAG pipeline with configurable document chunking, local BGE embeddings, session-filtered vector retrieval, recent conversation context, and LLM-generated responses.
- Developed anonymous session isolation across uploads, vector search, Redis chat memory, and appointment records, including idempotent session creation and browser persistence across refreshes.
- Added layered prompt-injection and safety checks for user input and generated answers, with fail-closed handling when the configured safety checks cannot produce a verdict.
- Built a multi-turn appointment workflow that extracts and validates name, email, date, and time, tracks incomplete requests in Redis, and persists completed bookings to a relational database.
- Delivered a React interface for document upload with progress reporting, conversational chat with citations, backend status, and appointment lookup.
- Added protected administrator routes and an optional scheduled cleanup workflow for expired document metadata and vector chunks.

Tailor these bullets to the role and keep only features you can explain and demonstrate. Avoid adding performance or user-scale metrics unless you have measured them.

---

## Demo


▶ [Watch the demo](https://youtu.be/_uKX9vYBv1w)


---

## Architecture

```mermaid
flowchart LR
    subgraph Client
        UI[React + Vite frontend]
    end

    subgraph Backend [FastAPI backend]
        ING[POST /ingest/upload]
        CHAT[POST /chat/message]
        HIST[GET /chat/history/id]
        BOOK[GET /chat/bookings/session-id]
        ADMIN[Admin-only /admin/sessions and /admin/bookings]
    end

    QD[(Qdrant vector store)]
    RD[(Redis chat memory)]
    DB[(SQLite / PostgreSQL)]
    GROQ[[Groq LLM API]]

    UI -->|fetch / XHR, JSON + multipart| Backend
    ING --> QD
    ING --> DB
    CHAT --> QD
    CHAT --> RD
    CHAT --> GROQ
    HIST --> RD
    CLR --> RD
    BOOK --> DB
```

The frontend never talks to Qdrant, Redis, or Groq directly — everything is mediated by the FastAPI layer. This keeps API keys and infra credentials server-side only.

---

## Tech Stack

| Layer              | Tool                                                                                 |
| ------------------ | ------------------------------------------------------------------------------------ |
| Frontend framework | React 18 + Vite                                                                      |
| Frontend styling   | Plain CSS (no UI framework), Source Serif 4 / Inter / IBM Plex Mono via Google Fonts |
| HTTP client        | Native `fetch` + `XMLHttpRequest`\*                                                  |
| Web framework      | FastAPI + Uvicorn                                                                    |
| Vector database    | Qdrant                                                                             |
| Chat memory        | Redis                                                                              |
| Metadata DB        | SQLite or PostgreSQL via SQLAlchemy                                                |
| Embeddings         | FastEmbed (`BAAI/bge-small-en-v1.5`, local CPU)                                     |
| LLM                | Groq API (openai/gpt-oss-20b)                                                       |
| Prompt guard       | Groq Llama Prompt Guard 2 (`meta-llama/llama-prompt-guard-2-86m`)                  |
| PDF parsing        | PyMuPDF                                                                              |
| Sentence chunking  | NLTK                                                                                 |

*`XMLHttpRequest` is used only for the upload endpoint, because `fetch` has no upload-progress event — that's the only way to drive a real progress bar.

---

## Prerequisites

- Python 3.11+
- Node.js 18+ and npm
- Docker Desktop (for Qdrant + Redis)
- A free Groq API key from [console.groq.com](https://console.groq.com)

---

## CORS

CORS is configured in the backend. Set `CORS_ORIGINS` to a comma-separated list of frontend origins. The default allows local Vite (`http://localhost:5173`) and the local Docker frontend (`http://localhost:3000`).

---

## Setup

### 1. Clone the repository

```
git clone https://github.com/Anup806/grounded-rag-assistant
cd grounded-rag-assistant
```

### 2. Backend — environment and dependencies

```
python -m venv .venv
.venv\Scripts\activate
pip install -r backend\requirements.txt
copy .env.example .env
```

Open `.env` and set your Groq key:

```
GROQ_API_KEY=your_actual_groq_api_key_here
```

### 3. Start Qdrant and Redis

```
docker compose up -d qdrant redis
docker ps
```

You should see `backend_qdrant` and `backend_redis` both `Up`.

### 4. Run the backend

```
cd backend
uvicorn app.main:app --reload
```

- API: `http://localhost:8000`
- Interactive docs: `http://localhost:8000/docs`

### 5. Frontend — environment and dependencies

In a new terminal, from the project root:

```
cd frontend
copy .env.example .env
npm install
npm run dev
```

- App: `http://localhost:5173`

The local frontend uses `http://localhost:8000` by default. Set `VITE_API_BASE_URL` in `frontend/.env` if the backend runs at another address.

---

## API Reference

### Health Check

#### `GET /`

Returns service status and a list of the two main API prefixes. Polled by the frontend's connection status indicator.

### Anonymous Session API

#### `POST /session`

Requires an `Idempotency-Key` header containing a client-generated UUID v4. The endpoint returns a backend-generated UUID v4; Redis remembers the key-to-session result for 24 hours so retries after a lost response reuse the same ID. The frontend keeps one key until it receives the session, and starts with a fresh key only when **New conversation** is selected.

### Document Ingestion API

#### `POST /ingest/upload`

Upload a PDF or TXT file and ingest it into the RAG system.

| Field    | Type   | Required | Description           |
| -------- | ------ | -------- | --------------------- |
| file     | File   | Yes      | PDF or TXT file       |
| strategy | String | Yes      | `fixed` or `sentence` |
| session_id | String | Yes | Active UUID v4 conversation capability |

```
curl -X POST "http://localhost:8000/ingest/upload" `
  -F "file=@C:\path\to\document.pdf" `
  -F "strategy=sentence" `
  -F "session_id=YOUR-UUID-V4"
```

Response:

```
{
  "message": "Document ingested successfully.",
  "document_id": 1,
  "filename": "document.pdf",
  "strategy_used": "sentence",
  "total_chunks_stored": 42
}
```

### Conversational RAG API

#### `POST /chat/message`

```
{ "session_id": "active-session-id", "message": "What is the refund policy?" }
```

When no saved session exists, the frontend calls `POST /session` for an opaque UUID v4 before showing chat or upload controls. The browser stores that ID in localStorage. Refreshes retain it; **New conversation** requests another ID. This is an anonymous browser/conversation session, not a verified user identity. The ID is a bearer capability: anyone who obtains it may access that session's data. There is no login, and the server cannot verify whether sessions belong to different people. Do not treat a display name or filename as ownership proof.

The backend logs session creation with the full ID only when `ENVIRONMENT=development` or `LOG_SESSION_IDS=true`; otherwise it logs `[redacted]`. Local `.env.example` sets development mode for local testing. Keep production at `ENVIRONMENT=production` and `LOG_SESSION_IDS=false`. Enable the opt-in only in a trusted local environment because the ID grants access. Message contents, appointment details, and personal data are not logged. The browser retains an initialization idempotency key until success; Redis caches that mapping for 24 hours so a retried request returns the same ID. Redis is already required for chat memory and pending bookings.

Each upload requires that session ID. Document metadata and every Qdrant chunk carry it, and retrieval always applies an exact session filter. A session can retrieve all of its own documents; an empty session gets no chunks. Appointment lookup is scoped the same way. localStorage is readable by JavaScript running on the page, so this design is not a substitute for authenticated accounts.

If the message contains complete appointment-booking details (name, email, date, time), the LLM extracts them and books the appointment instead of running retrieval.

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

## Known Issues (Resolved)

### Multi-turn booking state

During testing, the appointment-booking flow worked well when a user provided all required details in one message but it could fail when those details arrived across multiple turns. For example, if the user gave their name first and their email/date/time later, the assistant could still ask for fields that had already been provided.

The earlier root cause was routing every message through booking extraction whenever a Redis draft existed. Now an incomplete draft alone does not capture a turn: only a new booking request or a recognizable value for a missing field enters the booking flow. Deterministic parsing handles current-message name, email, date and time values; application code validates and normalizes values, merges valid corrections, and decides when to save. Status questions are answered from that session's saved appointment without discarding its draft. Say “cancel my booking” to explicitly abandon a draft. Pending state stays in Redis per session with its existing one-hour TTL. A completed valid appointment is saved once and the draft is cleared.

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
│   │   │   └── booking.py           # LLM-based booking detection and extraction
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

## License

Released under the [MIT License](LICENSE).
