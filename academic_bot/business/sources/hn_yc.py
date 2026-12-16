from __future__ import annotations

import html as html_lib
import re
from urllib.parse import urlparse
import httpx

from academic_bot.business.models import BusinessContact
from academic_bot.extractors import _looks_like_person_name, extract_academic_emails, match_email_to_author

URL_RE = re.compile(r"https?://[^\s<>\"')]+")


async def search_hn_startups(
    client: httpx.AsyncClient,
    query_terms: str,
    business_category: str = "",
    location_hint: str = "",
    hits_per_page: int = 25,
) -> tuple[list[BusinessContact], list[dict]]:
    """Query Hacker News Algolia (Launch HN / Show HN / Hiring) for real startups, websites, and founder emails."""
    clean_terms = re.sub(r"\b(?:startups?|companies|business)\b", "", query_terms, flags=re.IGNORECASE)
    clean_terms = re.sub(r"\s+", " ", clean_terms).strip()
    loc_token = location_hint.split(",")[0].strip() if location_hint else ""
    q = " ".join(p for p in (clean_terms, loc_token) if p) or "AI"
    contacts: list[BusinessContact] = []
    discovered_companies: list[dict] = []

    queries = [
        ("story", f"Launch HN {clean_terms or q}"),
        ("story", f"Show HN {clean_terms or q}"),
        ("comment", q),
    ]

    for tag, search_q in queries:
        try:
            resp = await client.get(
                "https://hn.algolia.com/api/v1/search",
                params={"query": search_q, "tags": tag, "hitsPerPage": hits_per_page},
                timeout=10.0,
            )
            if resp.status_code != 200:
                continue
            hits = resp.json().get("hits") or []
        except Exception:
            continue

        for h in hits:
            title = h.get("title") or ""
            raw_text = html_lib.unescape(h.get("story_text") or h.get("comment_text") or "")
            plain = re.sub(r"<[^>]+>", " ", raw_text)
            plain = re.sub(r"\s+", " ", plain).strip()
            oid = h.get("objectID") or ""
            hn_url = f"https://news.ycombinator.com/item?id={oid}" if oid else ""

            site_url = h.get("url") or ""
            if not site_url:
                for u in URL_RE.findall(plain):
                    host = (urlparse(u).hostname or "").lower()
                    if host and not any(skip in host for skip in ("ycombinator.com", "github.com", "twitter.com", "x.com", "linkedin.com", "youtube.com")):
                        site_url = u.rstrip(".,;)")
                        break

            # Extract company name from Launch HN / Show HN title or hiring header
            company_name = ""
            m_launch = re.match(r"^(?:Launch|Show)\s+HN:\s*([^(–\-:]+)", title, re.IGNORECASE)
            if m_launch:
                company_name = m_launch.group(1).strip()
            elif "|" in plain[:120]:
                company_name = plain.split("|", 1)[0].strip()[:60]
            elif site_url:
                host = (urlparse(site_url).hostname or "").replace("www.", "")
                company_name = host.split(".")[0].title()

            if site_url and company_name:
                discovered_companies.append(
                    {
                        "company_name": company_name,
                        "website": site_url,
                        "category": business_category or "Startups",
                        "location": location_hint,
                    }
                )

            # Extract self-introduced founders & emails directly in post/comment
            emails = extract_academic_emails(plain)
            m_intro = re.search(
                r"\b(?:I'm|I am|My name is|we are)\s+([A-Z][a-z]+\s+[A-Z][a-z]+)",
                plain,
            )
            founder_name = m_intro.group(1).strip() if m_intro and _looks_like_person_name(m_intro.group(1).strip()) else ""

            if founder_name:
                matched_email = match_email_to_author(founder_name, emails, total_authors=2) if emails else ""
                contacts.append(
                    BusinessContact(
                        full_name=founder_name,
                        designation="Founder",
                        company_name=company_name,
                        business_category=business_category or "Startups",
                        business_email=matched_email,
                        company_website=site_url,
                        location=location_hint,
                        source_url=hn_url or site_url,
                        source_type="hn_yc",
                    )
                )

    return contacts, discovered_companies
