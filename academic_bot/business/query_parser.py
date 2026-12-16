from __future__ import annotations

import re

from academic_bot.business.models import BUSINESS_CATEGORIES, BusinessSearchRequest

CATEGORY_HINTS: list[tuple[str, list[str]]] = [
    ("Startups", ["startup", "startups", "yc", "y combinator", "seed stage", "series a", "venture"]),
    ("SaaS and Technology", ["saas", "software", "tech", "technology", "cloud", "devtools", "cybersecurity", "ai", "ml"]),
    ("Healthcare", ["healthcare", "health", "biotech", "medtech", "clinical", "medical", "pharma", "healthtech"]),
    ("Finance", ["finance", "fintech", "banking", "payments", "insurtech", "wealth", "crypto"]),
    ("E-commerce", ["e-commerce", "ecommerce", "retail", "dtc", "shopify", "marketplace"]),
    ("Digital Marketing", ["digital marketing", "marketing", "seo", "growth agency", "advertising", "adtech"]),
    ("Real Estate", ["real estate", "proptech", "property", "housing", "construction"]),
    ("Manufacturing", ["manufacturing", "industrial", "hardware", "robotics", "supply chain", "semiconductor"]),
    ("Education", ["education", "edtech", "learning", "school", "training"]),
]

US_STATES: dict[str, str] = {
    "california": "California",
    "ca": "California",
    "new york": "New York",
    "ny": "New York",
    "texas": "Texas",
    "tx": "Texas",
    "massachusetts": "Massachusetts",
    "ma": "Massachusetts",
    "washington": "Washington",
    "wa": "Washington",
    "florida": "Florida",
    "fl": "Florida",
    "illinois": "Illinois",
    "il": "Illinois",
    "colorado": "Colorado",
    "georgia": "Georgia",
}

MAJOR_CITIES: dict[str, tuple[str, str, str]] = {
    "san francisco": ("San Francisco", "California", "United States"),
    "palo alto": ("Palo Alto", "California", "United States"),
    "los angeles": ("Los Angeles", "California", "United States"),
    "new york city": ("New York", "New York", "United States"),
    "nyc": ("New York", "New York", "United States"),
    "austin": ("Austin", "Texas", "United States"),
    "boston": ("Boston", "Massachusetts", "United States"),
    "seattle": ("Seattle", "Washington", "United States"),
    "chicago": ("Chicago", "Illinois", "United States"),
    "berlin": ("Berlin", "", "Germany"),
    "munich": ("Munich", "Bavaria", "Germany"),
    "paris": ("Paris", "", "France"),
    "amsterdam": ("Amsterdam", "", "Netherlands"),
    "london": ("London", "", "United Kingdom"),
    "stockholm": ("Stockholm", "", "Sweden"),
    "dublin": ("Dublin", "", "Ireland"),
    "madrid": ("Madrid", "", "Spain"),
    "milan": ("Milan", "", "Italy"),
    "bengaluru": ("Bengaluru", "Karnataka", "India"),
    "bangalore": ("Bengaluru", "Karnataka", "India"),
    "toronto": ("Toronto", "Ontario", "Canada"),
    "singapore": ("Singapore", "", "Singapore"),
}

COUNTRY_NAMES: dict[str, str] = {
    "united states": "United States",
    "usa": "United States",
    "us": "United States",
    "germany": "Germany",
    "france": "France",
    "netherlands": "Netherlands",
    "united kingdom": "United Kingdom",
    "uk": "United Kingdom",
    "canada": "Canada",
    "spain": "Spain",
    "italy": "Italy",
    "sweden": "Sweden",
    "ireland": "Ireland",
    "india": "India",
    "singapore": "Singapore",
    "switzerland": "Switzerland",
    "australia": "Australia",
}

ROLE_KEYWORDS: list[tuple[str, str]] = [
    ("co-founders", "Co-Founder"),
    ("co-founder", "Co-Founder"),
    ("founders", "Founder"),
    ("founder", "Founder"),
    ("ceos", "CEO"),
    ("ceo", "CEO"),
    ("ctos", "CTO"),
    ("cto", "CTO"),
    ("cfos", "CFO"),
    ("cfo", "CFO"),
    ("coos", "COO"),
    ("coo", "COO"),
    ("vp engineering", "VP Engineering"),
    ("vp of engineering", "VP Engineering"),
    ("vp sales", "VP Sales"),
    ("vp marketing", "VP Marketing"),
    ("head of growth", "Head of Growth"),
    ("managing director", "Managing Director"),
    ("directors", "Director"),
    ("director", "Director"),
    ("executives", "Executive"),
    ("leaders", "Leadership"),
]


def parse_business_query(prompt: str) -> BusinessSearchRequest:
    text = (prompt or "").strip()
    lower = text.lower()

    # 1. Lead count e.g. "Find 100 founders..."
    limit = 50
    m_num = re.search(r"\b(\d{1,3})\b", text)
    if m_num:
        val = int(m_num.group(1))
        if 1 <= val <= 200:
            limit = val

    # 2. Only with email signal
    only_email = any(
        k in lower
        for k in ("with email", "with emails", "business email", "business emails", "publicly available email")
    )

    # 3. Job title / designation
    titles: list[str] = []
    for kw, normalized in ROLE_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", lower):
            if normalized not in titles:
                titles.append(normalized)
    job_title = ", ".join(titles)

    # 4. City / State / Country
    city = ""
    state = ""
    country = ""

    for c_key, (c_name, st_name, co_name) in sorted(MAJOR_CITIES.items(), key=lambda x: len(x[0]), reverse=True):
        if re.search(rf"\b{re.escape(c_key)}\b", lower):
            city = c_name
            if st_name:
                state = st_name
            if co_name:
                country = co_name
            break

    if not state:
        for st_key, st_val in sorted(US_STATES.items(), key=lambda x: len(x[0]), reverse=True):
            if len(st_key) == 2:
                if re.search(rf"\b{re.escape(st_key.upper())}\b", text):
                    state = st_val
                    country = country or "United States"
                    break
            elif re.search(rf"\b{re.escape(st_key)}\b", lower):
                state = st_val
                country = country or "United States"
                break

    if not country:
        for co_key, co_val in sorted(COUNTRY_NAMES.items(), key=lambda x: len(x[0]), reverse=True):
            if len(co_key) <= 2:
                if re.search(rf"\b{re.escape(co_key.upper())}\b", text):
                    country = co_val
                    break
            elif re.search(rf"\b{re.escape(co_key)}\b", lower):
                country = co_val
                break

    # 5. Industry / Category
    industry = ""
    for cat, hints in CATEGORY_HINTS:
        if any(re.search(rf"\b{re.escape(h)}\b", lower) for h in hints):
            industry = cat
            break

    # 6. Subcategory / niche keywords (e.g. AI, B2B, Fintech, Biotech)
    sub_tokens: list[str] = []
    for niche in ("AI", "Generative AI", "LLM", "Fintech", "Biotech", "Robotics", "Cybersecurity", "Cloud", "Climate", "B2B", "SaaS"):
        if re.search(rf"\b{re.escape(niche)}\b", text, re.IGNORECASE):
            sub_tokens.append(niche)
    subcategory = ", ".join(sub_tokens[:3])

    # 7. Company name if "at <Company>"
    company_name = ""
    m_at = re.search(
        r"\bat\s+([A-Z][A-Za-z0-9&.\-\s]{1,50}?)(?=\s+(?:in|with|for|and)\b|$)",
        text,
    )
    if m_at:
        cand_co = m_at.group(1).strip(" ,.")
        if cand_co.lower() not in ("saas companies", "startups", "companies"):
            company_name = cand_co

    # Remaining keywords fallback
    kw_clean = text
    for pat in (
        r"^(?:find|search|get|show|give\s+me|list)\s+",
        r"\b\d{1,3}\b",
        r"\b(?:with\s+publicly\s+available\s+business\s+emails?|with\s+business\s+emails?|with\s+emails?|publicly\s+available)\b",
        r"\b(?:founders?|co-founders?|ceos?|ctos?|cfos?|coos?|directors?|leaders?|executives?|companies|startups?)\b",
    ):
        kw_clean = re.sub(pat, " ", kw_clean, flags=re.IGNORECASE)
    for loc in (city, state, country, company_name):
        if loc:
            kw_clean = re.sub(rf"\b(?:in|at|from)?\s*{re.escape(loc)}\b", " ", kw_clean, flags=re.IGNORECASE)
    kw_clean = re.sub(r"\b(?:of|in|at|for|with|and|or|the|a|an)\b", " ", kw_clean, flags=re.IGNORECASE)
    kw_clean = re.sub(r"\s+", " ", kw_clean).strip(" ,.")

    return BusinessSearchRequest(
        industry=industry or (BUSINESS_CATEGORIES[0] if subcategory else ""),
        subcategory=subcategory,
        country=country,
        state=state,
        city=city,
        company_name=company_name,
        job_title=job_title,
        keywords=kw_clean or subcategory,
        limit=limit,
        only_with_email=only_email,
    )
