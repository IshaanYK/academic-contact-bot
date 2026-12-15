# ScholarScout — US & EU Academic Contact Bot

Local FastAPI Web UI and CLI bot for discovering researchers at universities and research institutions across the **United States** and the **European Union (EU27)**.

For step-by-step instructions on installing, searching, verifying emails, and exporting results, see **[USAGE.md](USAGE.md)**.

## Features

- **Target Roles**: Current PhD students, PhD graduates working in academia (postdocs, faculty, lecturers, research scientists), and research scholars.
- **Search Filters**: Search by research field, country (US, all EU27, or any specific EU member state), institution name/abbreviation, or natural-language prompt.
- **9+ Free Live Sources**: Queries OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL EU, GitHub academic profiles, and university directory pages concurrently without paid API keys.
- **Strict Public Email Policy**: Extracts only publicly listed institutional emails (`mailto:`, plaintext, `{a, b}@uni.edu` grouped headers, and `[at]`/`[dot]` academic notations). Leaves the email blank (`""`) when none is listed and links to the exact source page.
- **Built-in Email Verification**: Validates syntax, institutional domains, DNS-over-HTTPS MX records, public-record presence (ORCID, PubMed, EuropePMC, OpenPGP, GitHub), and optional port-25 SMTP probing with catch-all detection.
- **Exports**: Copy all emails in one click or export to CSV and JSON.

## Quick Start

```bash
pip install -e .
python -m academic_bot.cli serve --port 8765
```

Then open `http://127.0.0.1:8765` (or run CLI searches directly; see [USAGE.md](USAGE.md)).

## Project Layout

```text
academic_bot/
  app.py              # FastAPI server, SSE streaming, CSV export, email verify API
  cli.py              # Typer + Rich CLI (`serve`, `search`, `verify`)
  engine.py           # Async multi-source discovery, paper pre-fetch cache, MX verification
  extractors.py       # Academic email, grouped header, role, and directory HTML parsers
  geo.py              # US + EU27 country/domain normalization and leak prevention
  models.py           # Pydantic request/response schemas
  query_parser.py     # Natural-language prompt parser
  verifier.py         # DNS-over-HTTPS MX, SMTP probe, and public-record corroboration
  sources/            # OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL, GitHub, Web
  static/index.html   # Linear HUD v2 dark web UI
tests/                # Unit and API tests
```

## Tests

```bash
python -m pytest -v
```
