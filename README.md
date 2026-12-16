# ScholarScout — Academic & B2B Contact Discovery Platform

ScholarScout is a dual-mode contact discovery and email verification platform combining:
- **Academic Search**: Finds PhD students, PhD graduates in academia, and research scholars across US & EU27 universities and research institutions.
- **Business Search**: Finds startup founders, executives, and decision-makers by industry, subcategory, country/state/city, company, company size, job title, and natural-language queries.

See **[USAGE.md](USAGE.md)** for full user instructions, **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** for cloud deployment (Render, Railway, Docker, Supabase/Postgres), **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for system design, and **[docs/TESTING_AND_COSTS.md](docs/TESTING_AND_COSTS.md)** for test results, API keys, and cost estimates.

## Key Capabilities

- **Dual-Mode Dashboard (Linear Dark HUD)**: Switch between **Academic Search** and **Business Search** with dynamic filters, natural-language bot prompts, live streaming progress, and source hit counters.
- **Real Open Data Sources (Zero Mandatory Keys)**:
  - *Academic*: OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL EU, GitHub, and university directory pages.
  - *Business*: YC directory, Hacker News launch/hiring feeds, GitHub Orgs & Founders, GLEIF LEI registry, SEC EDGAR, OpenAlex company entities, and live public company website crawling (`/team`, `/about`, `/leadership`, `/contact`, `/impressum`).
  - *Optional Paid Connectors*: `SERPER_API_KEY`, `TAVILY_API_KEY`, `HUNTER_API_KEY`, `APOLLO_API_KEY`.
- **Email Verification**: Validates syntax, domain type, live DNS-over-HTTPS MX records, public-record corroboration, and port-25 SMTP `RCPT TO` with catch-all detection. Never fabricates missing emails.
- **Workspace Persistence & Cloud Readiness**: Local SQLite (zero setup) or PostgreSQL/Supabase, Alembic migrations, optional email/password JWT auth, background search jobs, search history, saved leads, rate limiting, and **CSV / Excel (.xlsx) / JSON** exports.

## Quick Start (Local Mode)

```bash
pip install -e .
python -m academic_bot.cli serve --port 8765
```

Open `http://127.0.0.1:8765` (or double-click `start_bot.bat` on Windows).

## Tests

```bash
python -m pytest -v
```
