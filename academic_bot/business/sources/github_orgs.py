from __future__ import annotations

import asyncio
import re
import httpx

from academic_bot.business.models import BusinessContact
from academic_bot.extractors import extract_academic_emails, is_valid_academic_email, match_email_to_author
from academic_bot.sources.web_discovery import fetch_html

GITHUB_HEADERS = {
    "User-Agent": "ScholarScout/0.3",
    "Accept": "application/vnd.github+json",
}


async def search_github_business_leads(
    client: httpx.AsyncClient,
    query_terms: str,
    business_category: str = "",
    location_hint: str = "",
    company_query: str = "",
) -> tuple[list[BusinessContact], list[dict]]:
    """Discover tech/startup orgs and public founder/executive/engineering profiles via GitHub API."""
    contacts: list[BusinessContact] = []
    discovered_companies: list[dict] = []

    clean_q = re.sub(r"\b(?:startups?|companies|business)\b", "", company_query or query_terms, flags=re.IGNORECASE)
    clean_q = re.sub(r"\s+", " ", clean_q).strip()
    loc_token = location_hint.split(",")[0].strip() if location_hint else ""
    loc_expr = f"location:{loc_token}" if loc_token and " " not in loc_token else ""
    q_org = " ".join(p for p in ("type:org", clean_q, loc_expr) if p).strip()
    q_users = " ".join(p for p in ("founder", clean_q, loc_expr) if p).strip()

    async def _search_orgs() -> list[dict]:
        try:
            r = await client.get(
                "https://api.github.com/search/users",
                params={"q": q_org, "per_page": 8},
                headers=GITHUB_HEADERS,
                timeout=8.0,
            )
            if r.status_code != 200:
                return []
            return r.json().get("items") or []
        except Exception:
            return []

    async def _search_users() -> list[dict]:
        try:
            r = await client.get(
                "https://api.github.com/search/users",
                params={"q": q_users, "per_page": 20},
                headers=GITHUB_HEADERS,
                timeout=8.0,
            )
            if r.status_code != 200:
                return []
            return r.json().get("items") or []
        except Exception:
            return []

    orgs, users = await asyncio.gather(_search_orgs(), _search_users(), return_exceptions=True)
    orgs = orgs if isinstance(orgs, list) else []
    users = users if isinstance(users, list) else []

    sem = asyncio.Semaphore(6)

    async def _inspect_org(login: str) -> None:
        async with sem:
            try:
                r = await client.get(f"https://api.github.com/orgs/{login}", headers=GITHUB_HEADERS, timeout=6.0)
                if r.status_code != 200:
                    return
                o = r.json()
                blog = (o.get("blog") or "").strip()
                if blog and not blog.startswith("http"):
                    blog = "https://" + blog
                name = (o.get("name") or login).strip()
                loc = (o.get("location") or location_hint).strip()
                if blog:
                    discovered_companies.append(
                        {
                            "company_name": name,
                            "website": blog,
                            "category": business_category or "SaaS and Technology",
                            "location": loc,
                        }
                    )
            except Exception:
                pass

    async def _inspect_user(login: str) -> None:
        async with sem:
            try:
                r = await client.get(f"https://api.github.com/users/{login}", headers=GITHUB_HEADERS, timeout=6.0)
                if r.status_code != 200:
                    return
                u = r.json()
                full_name = (u.get("name") or "").strip()
                if not full_name or " " not in full_name:
                    return
                bio = (u.get("bio") or "").strip()
                company = (u.get("company") or "").strip().lstrip("@")
                loc = (u.get("location") or "").strip()
                blog = (u.get("blog") or "").strip()
                if blog and not blog.startswith("http"):
                    blog = "https://" + blog
                email = (u.get("email") or "").strip().lower()
                if email and not is_valid_academic_email(email):
                    email = ""

                src_url = u.get("html_url") or f"https://github.com/{login}"
                if not email and blog and "linkedin.com" not in blog.lower():
                    html = await fetch_html(client, blog)
                    if html:
                        found_ems = extract_academic_emails(html[:120_000])
                        if found_ems:
                            matched = match_email_to_author(full_name, found_ems, total_authors=2)
                            if not matched:
                                # On a single-person personal site, also match first name (adam@far.ai) or exact initials (ch@tensoropera.com)
                                parts = [re.sub(r"[^a-z]", "", p.lower()) for p in full_name.split() if len(p) >= 2]
                                if len(parts) >= 2:
                                    first, last = parts[0], parts[-1]
                                    initials = first[0] + last[0]
                                    for cand in found_ems:
                                        loc_part = re.sub(r"[^a-z]", "", cand.split("@", 1)[0].lower())
                                        if (len(first) >= 4 and first in loc_part) or loc_part == initials:
                                            matched = cand
                                            break
                            if matched:
                                email = matched
                                src_url = blog
                            elif len(found_ems) == 1:
                                email = found_ems[0]
                                src_url = blog

                # Determine designation from bio
                designation = ""
                for role_kw in ("Co-Founder", "Founder", "CEO", "CTO", "VP", "Director", "Head of", "Engineer", "Architect"):
                    if role_kw.lower() in bio.lower():
                        designation = role_kw
                        break
                if not designation and bio:
                    designation = bio[:60]

                contacts.append(
                    BusinessContact(
                        full_name=full_name,
                        designation=designation,
                        company_name=company,
                        business_category=business_category or "SaaS and Technology",
                        business_email=email,
                        profile_url=u.get("html_url") or f"https://github.com/{login}",
                        company_website=blog,
                        location=loc,
                        source_url=src_url,
                        source_type="github",
                    )
                )
            except Exception:
                pass

    tasks = [asyncio.create_task(_inspect_org(o["login"])) for o in orgs[:8] if o.get("login")] + [
        asyncio.create_task(_inspect_user(u["login"])) for u in users[:16] if u.get("login")
    ]
    if tasks:
        await asyncio.wait(tasks, timeout=14.0)
    return contacts, discovered_companies
