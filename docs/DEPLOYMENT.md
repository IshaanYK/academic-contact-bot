# ScholarScout Cloud Deployment Guide

This guide covers deploying ScholarScout to **Render**, **Railway**, or **Docker + Supabase PostgreSQL** while keeping local execution (`sqlite:///./scholarscout.db`) intact.

---

## 1. Environment Variables

Copy `.env.example` to `.env` locally or configure these variables in your cloud host:

| Variable | Required | Default | Description |
|---|---|---|---|
| `ENVIRONMENT` | No | `local` | Set to `production` in cloud deployments |
| `DATABASE_URL` | Cloud only | `sqlite:///./scholarscout.db` | PostgreSQL / Supabase connection string (`postgresql://...`) |
| `JWT_SECRET_KEY` | Yes (prod) | Auto-generated locally | Long random secret for signing JWT login tokens |
| `AUTH_REQUIRED` | No | `false` | Set `true` in multi-user cloud deployments to require login |
| `CORS_ORIGINS` | No | `*` | Comma-separated allowed origins (set to your domain in prod) |
| `RATE_LIMIT_PER_MINUTE` | No | `60` | Per-IP rate limit for search & verify endpoints |
| `SERPER_API_KEY` | Optional | `""` | Google Search API key for broader B2B company website discovery |
| `TAVILY_API_KEY` | Optional | `""` | Tavily AI search key for leadership page discovery |
| `HUNTER_API_KEY` | Optional | `""` | Hunter.io domain search key for business email enrichment |
| `APOLLO_API_KEY` | Optional | `""` | Apollo.io people search key (optional B2B integration) |
| `SEC_USER_AGENT` | No | `ScholarScout/0.3 (contact@localhost)` | Required User-Agent string for SEC EDGAR requests |

---

## 2. Database Setup (PostgreSQL / Supabase)

1. Create a free PostgreSQL database on **Supabase** or **Render Postgres** / **Railway Postgres**.
2. Copy the connection string (`postgresql://postgres:<password>@<host>:5432/postgres`).
3. Run Alembic migrations:
   ```bash
   export DATABASE_URL="postgresql://..."
   alembic upgrade head
   ```
   > Note: The provided `Dockerfile` runs `alembic upgrade head` automatically on startup before launching Uvicorn.

---

## 3. Deploy to Render

1. Push your feature branch (or merged branch) to GitHub.
2. In Render, click **New + -> Blueprint** and select this repository (`render.yaml` is already configured).
3. Render provisions:
   - `scholarscout-platform` (Docker web service, health check `/api/health`)
   - `scholarscout-db` (managed PostgreSQL database)
4. Optionally set `AUTH_REQUIRED=true` and add any optional API keys (`SERPER_API_KEY`, `HUNTER_API_KEY`, etc.) under **Environment**.

---

## 4. Deploy to Railway

1. Create a new Railway project and connect your GitHub repository (`railway.toml` and `Dockerfile` are ready).
2. Add a **PostgreSQL** service in the same Railway project.
3. Link `DATABASE_URL=${{Postgres.DATABASE_URL}}` and set `ENVIRONMENT=production` + `JWT_SECRET_KEY=<random-32-byte-string>`.
4. Railway builds the Docker image, runs `alembic upgrade head`, and verifies `/api/health`.

---

## 5. Run with Docker Compose (Self-Hosted / Local Postgres)

```bash
docker compose up --build -d
```

- App: `http://localhost:8765`
- Health check: `http://localhost:8765/api/health`
- PostgreSQL: `localhost:5432` (persisted in Docker volume `pgdata`)

---

## 6. Security Checklist for Production

- Generate a strong `JWT_SECRET_KEY`: `python -c "import secrets; print(secrets.token_urlsafe(32))"`
- Set `AUTH_REQUIRED=true` if hosting publicly for multiple users so saved leads and search history stay isolated per user account.
- Restrict `CORS_ORIGINS` to your deployed frontend domain.
- Never commit `.env` or API keys to Git.
