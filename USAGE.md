# How to Use ScholarScout

ScholarScout finds current PhD students, PhD graduates working in academia (postdocs, faculty, lecturers, research scientists), and research scholars at universities and research institutions in the **United States** and the **European Union (EU27)**.

It pulls publicly listed academic emails from live open sources without paid API keys, checks DNS MX records, and leaves the email field blank whenever no public email is listed on the source page.

---

## 1. Install

Requires **Python 3.11+**.

```bash
git clone https://github.com/IshaanYK/academic-contact-bot.git
cd academic-contact-bot

python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e .
```

> If you only want the CLI and API without installing in editable mode, install dependencies via `pip install .` or `pip install fastapi uvicorn httpx beautifulsoup4 lxml pydantic pymupdf typer rich psutil`.

---

## 2. Launch the Web Bot UI

### Option A: From any terminal (recommended)

```bash
python -m academic_bot.cli serve --port 8765
```

Open `http://127.0.0.1:8765` in your browser.

If port `8765` is already held by an older ScholarScout instance, `serve` replaces it cleanly. If another app holds `8765`, it selects the next free port and prints the URL.

### Option B: Windows one-click launcher

Double-click `start_bot.bat` inside the repository folder. It clears any stale process on port `8765`, opens `http://127.0.0.1:8765`, and starts the server.

---

## 3. Searching in the Web UI

You can search in two ways:

1. **Natural-Language Prompt (`Ask Bot`)**:
   Type a request such as:
   - `Find PhD students and postdocs working on robotics at MIT or in Germany`
   - `Find research scholars working on quantum error correction in France`
   Click **Ask Bot**. ScholarScout parses the topic, target roles, country, and institution, fills the filters, and runs the search.

2. **Structured Filters**:
   - **Research Field / Topic**: Any topic, e.g. `machine learning`, `CRISPR`, `computer vision`, `federated learning`.
   - **Country (US or EU27)**: `All (US + EU27)`, `United States`, `European Union (All 27)`, or any individual EU member state.
   - **Institution (Optional)**: Full name or abbreviation (`MIT`, `Harvard`, `Stanford`, `TU Munich`, `INRIA`, `KU Leuven`, `TU Delft`).
   - **Role Checkboxes**: Toggle `PhD Students`, `PhD Graduates in Academia`, and `Research Scholars`.
   - **Only show rows with email**: Check this to hide rows where no public email was listed. Leave unchecked to see all matching researchers (missing emails remain blank).

### Working with Results

- **Source Telemetry Strip**: Shows live counts per source (`ORCID`, `arXiv`, `PubMed`, `OpenAlex`, `OA Papers`, `OpenReview`, `EuropePMC`, `HAL EU`, `GitHub`, `Uni Pages`).
- **Quick Filter Bar**: Filter loaded results locally by keyword or switch tabs (`All Rows`, `Has Email`, `PhD Students`, `Scholars`, `PhD Grads`) without re-running the search.
- **Logs**: Toggle the live execution log drawer to inspect what each step found.
- **Export**: Click **Copy All Emails**, **Export CSV**, or **Export JSON**.

---

## 4. Email Verification

ScholarScout runs two layers of verification:

1. **Automatic MX Verification during Search**:
   Every extracted email is checked against live DNS-over-HTTPS (`dns.google` / `cloudflare-dns.com`) MX/A records. Broken or non-deliverable domains are cleared automatically; passing addresses display `Valid · MX OK`.

2. **Standalone Verifier (`Verify Any Email` bar / CLI / API)**:
   Paste any email address to check:
   - Syntax and institutional/non-webmail domain check
   - Live DNS MX records and mail provider (`Google Workspace`, `Microsoft 365`, `DFN`, `Proofpoint`, etc.)
   - Public-record corroboration across ORCID, EuropePMC, PubMed, OpenPGP (`keys.openpgp.org`), and GitHub
   - Port-25 SMTP `RCPT TO` probe with catch-all detection (when port 25 is not blocked by your ISP)

   Possible outcomes:
   - `VERIFIED`: Confirmed via live SMTP `250 OK` (non-catch-all) or found in live public academic records + valid MX.
   - `UNCONFIRMED MAILBOX`: Domain MX is active, but SMTP port 25 was blocked/catch-all and the address was not found in public academic indexes.
   - `INVALID`: Malformed syntax, missing DNS MX records, or explicit `550 5.1.1` user-unknown rejection.

---

## 5. CLI Usage

Run searches directly from the terminal:

```bash
# Search US + EU and export only verified emails to CSV
python -m academic_bot.cli search --field "machine learning" --country "All (US + EU)" --only-email --csv ml_contacts.csv

# Search a specific EU institution and save JSON
python -m academic_bot.cli search --field "computer vision" --country "Germany" --institution "TU Munich" --json tum_cv.json

# Natural-language prompt
python -m academic_bot.cli search --prompt "Find PhD students working on robotics at MIT" --only-email

# Verify a single email
python -m academic_bot.cli verify patpat@media.mit.edu
```

---

## 6. HTTP API Endpoints

- `GET /api/health` — Server health check
- `GET /api/countries` — Supported US/EU27 presets and country list
- `POST /api/parse` — Parse a natural-language prompt into structured `SearchRequest` JSON
- `POST /api/search` — Synchronous JSON search (`SearchRequest` body)
- `POST /api/search/stream` — Server-Sent Events (`text/event-stream`) live search
- `POST /api/verify-email` — Verify an email (`{"email": "...", "check_smtp": true}`)
- `POST /api/export/csv` — Download results as `academic_contacts.csv`

---

## 7. Run Tests

```bash
python -m pytest -v
```
