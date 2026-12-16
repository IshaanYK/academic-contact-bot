# Required/Optional API Keys, Cost Estimates, Testing Report & Limitations

## 1. Required vs. Optional API Keys

### Required Keys: **None**
Both **Academic Search** and **Business Search** run out of the box using free, open APIs and public web pages:
- **Academic**: OpenAlex, ORCID Public API, arXiv Atom + PDF/HTML, PubMed E-utilities, EuropePMC, OpenReview, HAL EU, GitHub public profiles, university directories, and DNS-over-HTTPS (`dns.google` / `cloudflare-dns.com`).
- **Business**: YC public company directory, Hacker News Algolia (`Launch HN` / `Show HN` / hiring threads), GitHub Organizations & Founder profiles, GLEIF Legal Entity Registry, SEC EDGAR public companies, OpenAlex `type:company` records, and direct crawling of public company `/team`, `/about`, `/leadership`, `/contact`, and `/impressum` pages.

### Optional Paid API Keys (Configurable via `.env`)
- `SERPER_API_KEY`: Broadens Google search discovery for company team & leadership pages beyond directories.
- `TAVILY_API_KEY`: Alternative search discovery for company websites & leadership pages.
- `HUNTER_API_KEY`: Enriches corporate domains when public team pages omit individual emails.
- `APOLLO_API_KEY`: Optional B2B directory search when higher volume or corporate metadata is needed.

---

## 2. Estimated Monthly Hosting & API Costs

| Setup Tier | Hosting + Database | Optional APIs | Estimated Monthly Cost |
|---|---|---|---|
| **Local Mode** | Your PC (SQLite) | None (Free public sources) | **\$0 / month** |
| **Cloud Starter (Free Tier)** | Render Free Web + Supabase Free Postgres (500 MB) | None | **\$0 / month** *(sleeps on inactivity)* |
| **Cloud Always-On (Small Team)** | Railway Hobby (\$5/mo) or Render Starter (\$7/mo) + Postgres (\$5–7/mo) or Supabase Free | None | **\$5 – \$14 / month** |
| **Growth B2B Enrichment** | Railway / Render Starter (\$12–15/mo) | Serper (\$50/50k searches) + Hunter Starter (\$49/mo) | **\$60 – \$115 / month** |

---

## 3. Regression & Integration Testing Report

- **Automated Test Suite (`pytest -v`)**: **21/21 passed** across 4 test files:
  - `tests/test_geo_and_extractors.py`: US + EU27 filtering, `.edu.cn`/`.ac.uk` leak prevention, grouped `{a, b}@domain` & `[at]`/`[dot]` email extraction, role classification, academic directory & homepage parsing.
  - `tests/test_engine_and_api.py`: Natural-language query parsing, institution alias expansion, Academic API & CSV export, port cleanup.
  - `tests/test_verifier.py`: DNS-over-HTTPS MX lookup, SMTP `550 5.7.1` policy-block vs `550 5.1.1` user-unknown classification, blank/syntax validation.
  - `tests/test_business_search.py`: Natural-language B2B parsing (`"Find 100 founders of AI startups in California..."`, Berlin SaaS CTOs), company leadership HTML extraction, deduplication, confidence scoring.
  - `tests/test_platform_api.py`: `/api/health`, `/api/config/capabilities`, JWT registration/login & per-user lead isolation, Business Search API & history persistence, background job creation/lookup, Excel `.xlsx` export verification via `openpyxl`, and sliding-window rate limiter (`429`).
- **Database Migrations**: Verified `alembic upgrade head` (`0001_initial_schema`) cleanly creates `users`, `search_jobs`, and `saved_leads`.
- **Live End-to-End Checks**:
  - Academic live searches verified (`machine learning` US+EU -> 131+ emails; `cancer immunotherapy` US -> 149 emails; `INRIA` -> 26 emails).
  - Business live search (`"Find 25 founders of AI startups in California"`) verified real California AI founders (`HIRO Industries`, `Sculpta`, `Contour`, `Repovive`, `Vibe Robotics`, `Dualizer`) with LinkedIn/website URLs, leaving unlisted emails strictly blank.
  - Playwright Chromium live UI verification confirmed switching between Academic & Business modes, saving leads, viewing History & Jobs, and zero browser page errors.

---

## 4. Known Limitations

1. **Free B2B Email Coverage on Early-Stage Websites**: Many early-stage startup landing pages are JS-heavy SPAs or intentionally omit personal founder emails (showing only forms or `hello@`). When no public personal email exists on the page or in open profiles, ScholarScout strictly leaves `business_email` blank rather than guessing `first@company.com`. Adding `HUNTER_API_KEY` or `SERPER_API_KEY` significantly increases email coverage for private companies.
2. **SMTP Port-25 Residential ISP Blocks**: Home/cloud IPs blocked by Spamhaus/ISP port-25 rules cannot complete direct `RCPT TO` checks on Microsoft 365/Google Workspace servers. ScholarScout flags these honestly as `unconfirmed_mailbox` unless corroborated by a public source + active MX (`verified_public_and_mx`).
3. **Unauthenticated GitHub API Rate Limit**: GitHub restricts unauthenticated API calls to 60 requests/hour per IP.
4. **In-Memory Background Job Execution**: Background jobs run in-process via FastAPI `asyncio.create_task` and persist results in SQLite/PostgreSQL. For very high multi-worker scale, swap the worker trigger to Celery/Redis or ARQ while keeping the `SearchJob` table schema.
