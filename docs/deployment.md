# Local deployment and operations

## Docker Compose

The Compose file starts Qdrant, Redis, the FastAPI backend, and the React frontend:

```powershell
Copy-Item .env.example .env
# Set GROQ_API_KEY in .env before starting the backend.
docker compose up -d --build
```

The frontend is served on port `3000`, the API on `8000`, Qdrant on `6333`/`6334`, and Redis on `6379`. Compose persists Qdrant and Redis data in named volumes and mounts the backend directory for its SQLite file. The frontend API URL is compiled into its image; override the build argument when the browser must reach the backend at another address:

```powershell
docker compose build --build-arg VITE_API_BASE_URL=http://localhost:8000 frontend
docker compose up -d
```

Stop the services with `docker compose down`. `docker compose down -v` also removes the named Qdrant and Redis volumes.

The backend loads settings from the repository-root `.env` or environment variables. Important settings are `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_GUARD_MODEL`, `QDRANT_URL`, optional `QDRANT_API_KEY`, `REDIS_URL`, `DATABASE_URL`, `CORS_ORIGINS`, and optional `ADMIN_API_KEY`. `DATABASE_URL` can point to SQLite or PostgreSQL; PostgreSQL support uses `psycopg2-binary`.

## Document cleanup

The app does not schedule document cleanup. Run a recurring job using the backend environment to remove document metadata and vectors older than 24 hours:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m app.services.cleanup
```

The cleanup operation retries Qdrant deletions on a later run if one fails. It does not delete saved bookings or Redis chat history.

## Deployment caveats

- The Compose file has no health checks; `depends_on` controls startup order but does not wait for Qdrant or Redis readiness.
- Compose publishes Qdrant and Redis ports on the host. Do not expose these ports publicly without network controls.
- The Qdrant Compose image uses the mutable `latest` tag. Pin and test an explicit version before reproducible deployments.
- The Compose frontend image uses Nginx, while the API URL is set at build time. A changed API host requires rebuilding the frontend.
- `ADMIN_API_KEY` must remain backend-only. The browser session UUID is stored in `localStorage` and is not a substitute for authenticated accounts.
- The app has no request rate limiting or upload-size limit in the API route. Add appropriate ingress limits and authentication before exposing it to untrusted traffic.
- On startup, legacy document metadata without session ownership causes the configured Qdrant collection to be recreated as part of the privacy migration. Back up any existing collection before upgrading from that schema.
- NLTK tokenizer data is checked/downloaded during backend startup. A deployment without network access must already have the required tokenizer data available.
