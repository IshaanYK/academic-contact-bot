from __future__ import annotations

import asyncio
import httpx

from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    is_valid_academic_email,
    match_email_to_author,
)
from academic_bot.geo import (
    COUNTRY_NAME_BY_CODE,
    email_matches_target_country,
    infer_country_from_host,
    url_matches_us_or_eu,
)
from academic_bot.models import ResearcherContact
from academic_bot.sources.web_discovery import fetch_html

GITHUB_HEADERS = {
    "User-Agent": "AcademicContactBot/0.1",
    "Accept": "application/vnd.github+json",
}


async def search_github_academic_contacts(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_query: str = "",
    per_page: int = 10,
) -> list[ResearcherContact]:
    """Find academic researchers via GitHub public profiles and their linked homepages."""
    parts = [p.strip() for p in (research_field, institution_query, "PhD OR postdoc OR researcher") if p.strip()]
    if not parts:
        return []
    if not institution_query.strip() and len(country_codes) <= 2:
        c_names = [COUNTRY_NAME_BY_CODE.get(c, "") for c in country_codes if c]
        if c_names:
            parts.append(c_names[0])

    q = " ".join(parts)
    try:
        resp = await client.get(
            "https://api.github.com/search/users",
            params={"q": q, "per_page": per_page},
            headers=GITHUB_HEADERS,
            timeout=8.0,
        )
        if resp.status_code != 200:
            return []
        items = resp.json().get("items") or []
    except Exception:
        return []

    sem = asyncio.Semaphore(6)

    async def _inspect_user(login: str) -> ResearcherContact | None:
        async with sem:
            try:
                r = await client.get(f"https://api.github.com/users/{login}", headers=GITHUB_HEADERS, timeout=6.0)
                if r.status_code != 200:
                    return None
                u = r.json()
            except Exception:
                return None

            name = (u.get("name") or "").strip()
            if not name or " " not in name:
                return None

            bio = (u.get("bio") or "").strip()
            company = (u.get("company") or "").strip().lstrip("@")
            location = (u.get("location") or "").strip()
            blog = (u.get("blog") or "").strip()
            if blog and not blog.startswith("http"):
                blog = "https://" + blog
            email = (u.get("email") or "").strip().lower()
            source_url = u.get("html_url") or f"https://github.com/{login}"

            combined_text = f"{bio} {company} {location}"
            cat, lbl = classify_role(combined_text)

            if email and not (is_valid_academic_email(email) and email_matches_target_country(email, country_codes)):
                email = ""

            if not email and blog:
                html = await fetch_html(client, blog)
                if html:
                    found = [
                        e for e in extract_academic_emails(html[:120_000])
                        if email_matches_target_country(e, country_codes)
                    ]
                    matched = match_email_to_author(name, found, total_authors=2) if found else ""
                    if matched:
                        email = matched
                        source_url = blog
                    if not cat:
                        cat, lbl = classify_role(html[:10_000])

            if not email:
                return None

            if institution_query.strip():
                q_low = institution_query.strip().lower()
                if q_low not in combined_text.lower() and q_low not in email.lower() and q_low not in source_url.lower():
                    return None

            dom = email.split("@", 1)[1]
            country = infer_country_from_host(dom)
            return ResearcherContact(
                name=name,
                current_role=lbl or "Academic Researcher",
                role_category=cat or "PhD Graduate in Academia",
                institution=company or institution_query.strip() or dom,
                country=country,
                research_area=research_field,
                email=email,
                source_url=source_url,
                source_type="github",
            )

    tasks = [asyncio.create_task(_inspect_user(it["login"])) for it in items[:8] if it.get("login")]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=10.0)
    for p in pending:
        p.cancel()
    out: list[ResearcherContact] = []
    for dt in done:
        try:
            r = dt.result()
            if isinstance(r, ResearcherContact):
                out.append(r)
        except Exception:
            pass
    return out
