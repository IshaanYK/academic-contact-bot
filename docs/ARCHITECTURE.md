# ScholarScout Architecture Audit & Multi-Mode Platform Design

## Phase 1 Audit Summary (Existing `main` Baseline)

The baseline codebase (`v0.2.0`) provides a local academic researcher discovery engine and Linear-styled dark web HUD:

- **Entrypoints**:
  - `academic_bot/app.py`: FastAPI server (`GET /`, `GET /api/health`, `GET /api/countries`, `POST /api/parse`, `POST /api/search`, `POST /api/search/stream`, `POST /api/verify-email`, `POST /api/export/csv`).
  - `academic_bot/cli.py`: Typer + Rich CLI (`serve`, `search`, `verify`) with automatic stale-port cleanup (`psutil`).
- **Academic Engine**:
  - `academic_bot/engine.py`: Async discovery orchestrator querying OpenAlex (`sources/openalex.py`), ORCID (`sources/orcid.py`), arXiv (`sources/arxiv.py`), PubMed (`sources/pubmed.py`), EuropePMC (`sources/europepmc.py`), OpenReview (`sources/openreview.py`), HAL EU (`sources/hal.py`), GitHub (`sources/github_academic.py`), and university pages (`sources/web_discovery.py`).
  - `academic_bot/extractors.py`: Extracts public emails (`mailto:`, plaintext, `{a, b}@domain` grouped headers, `[at]`/`[dot]` notations), classifies academic roles, and parses single/multi-person HTML pages.
  - `academic_bot/geo.py`: Enforces US + EU27 scope and blocks non-target TLDs (`.edu.cn`, `.ac.uk`, etc.).
  - `academic_bot/verifier.py`: Validates syntax, academic/institutional domains, DNS-over-HTTPS MX records (`dns.google` / `cloudflare-dns.com`), public-record corroboration, and optional SMTP `RCPT TO` with catch-all detection.
  - `academic_bot/static/index.html`: Single-file Linear HUD v2 dark frontend (`#010102` canvas, `#23252a` hairlines, `#00F0FF` cyan, `#FFE600` yellow).

## Upgrade Architecture (`feat/business-cloud-upgrade`)

1. **Zero-Breakage Preservation**: All existing Academic APIs, CLI commands, extractors, and UI behaviors remain intact.
2. **Configuration & Persistence**:
   - `academic_bot/config.py`: `pydantic-settings` configuration with SQLite default (`sqlite:///./scholarscout.db`) for zero-config local execution and `DATABASE_URL` support for PostgreSQL / Supabase in cloud deployments.
   - `academic_bot/db.py` + `alembic/`: SQLAlchemy 2.0 models (`User`, `SearchJob`, `SavedLead`) and migrations.
   - `academic_bot/auth.py`: Bcrypt + JWT email/password authentication with seamless anonymous local mode fallback.
3. **Business Discovery Module (`academic_bot/business/`)**:
   - Modular connectors for GLEIF LEI registry, Hacker News / YC launch & hiring feeds, GitHub Organizations & members, OpenAlex company entities, SEC EDGAR public companies, public company website crawling (`/team`, `/about`, `/leadership`, `/founders`, `/contact`, `/impressum`), and optional paid search/enrichment adapters (`SERPER_API_KEY`, `TAVILY_API_KEY`, `HUNTER_API_KEY`, `APOLLO_API_KEY`).
   - Shared email verification (`academic_bot/verifier.py`) extended to support corporate business domains while strictly rejecting free webmail / generic junk and never fabricating addresses.
4. **Cloud Packaging**:
   - `Dockerfile`, `docker-compose.yml`, `render.yaml`, `railway.toml`, `.env.example`, and sliding-window rate limiting (`academic_bot/rate_limit.py`).
