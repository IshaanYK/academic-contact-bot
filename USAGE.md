# How to Use ScholarScout (Academic & Business Modes)

ScholarScout supports two discovery modes from one unified interface and CLI:
1. **Academic Search** — US & EU27 PhD students, academic PhD graduates (postdocs, faculty, lecturers), and research scholars.
2. **Business Search** — B2B founders, executives, and team contacts filtered by industry, subcategory, country/state/city, company, size, job title, and keywords.

---

## 1. Install & Run Locally

Requires **Python 3.11+**. Local mode uses SQLite automatically (`scholarscout.db`) with zero cloud setup or API keys required.

```bash
git clone https://github.com/IshaanYK/academic-contact-bot.git
cd academic-contact-bot
pip install -e .
python -m academic_bot.cli serve --port 8765
```

Open `http://127.0.0.1:8765` (or double-click `start_bot.bat` on Windows).

---

## 2. Using the Dashboard

### Switching Modes
Use the top-right switcher to toggle between **Academic Search** and **Business Search**.

### Academic Search Mode
- **Natural Language (`Ask Bot`)**: e.g. `Find PhD students and postdocs working on robotics at MIT or in Germany`
- **Filters**: Research Field, Country (`All (US + EU27)`, `United States`, `European Union`, or any EU27 country), Institution, Role checkboxes, and `Only show rows with email`.

### Business Search Mode
- **Natural Language (`Ask Business Bot`)**: e.g. `Find 100 founders of AI startups in California with publicly available business emails.`
- **Filters**: Industry/Category (or any custom category), Subcategory, Country, State, City, Company Name/Domain, Company Size, Job Title/Designation, Keywords, Leads Required (`1-200`), and `Only with business email`.
- **Output Columns**: Full Name, Designation, Company & Category, Business Email + Verification Status, Profile & Company Website, Location, Confidence (`High` / `Medium` / `Low` + %), and Source URL. Unavailable fields remain blank.

### Workspace Tabs & Bulk Actions
- **Queue Job**: Run searches asynchronously in the background and monitor/load them later under **History & Background Jobs**.
- **Saved Leads**: Check rows in the table (or Select All) and click **Save Leads** to store them in your database. View, delete, or export saved leads anytime under **Saved Leads**.
- **Accounts (Sign In / Register)**: Use **Local Mode · Sign In** in the top bar to register an email/password account so your search history and saved leads are isolated to your account.
- **Exports**: Copy selected/filtered emails or download **CSV**, **Excel (.xlsx)**, or **JSON**.

---

## 3. CLI Commands

```bash
# Start Web Dashboard
python -m academic_bot.cli serve --port 8765

# Academic Search
python -m academic_bot.cli search --field "machine learning" --country "All (US + EU)" --only-email --csv ml.csv

# Business Search (with Excel export)
python -m academic_bot.cli business --prompt "Find 25 founders of AI startups in California" --xlsx ai_founders.xlsx

# Verify an Email
python -m academic_bot.cli verify patpat@media.mit.edu
```

---

## 4. Cloud Deployment

See **[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)** for deploying to Render, Railway, or Docker + Supabase PostgreSQL, and **[docs/TESTING_AND_COSTS.md](docs/TESTING_AND_COSTS.md)** for API keys, cost estimates, and limitations.
