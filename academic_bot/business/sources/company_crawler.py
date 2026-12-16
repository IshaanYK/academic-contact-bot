from __future__ import annotations

import asyncio
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag
import httpx

from academic_bot.business.models import BusinessContact
from academic_bot.extractors import (
    _looks_like_person_name,
    extract_academic_emails,
    match_email_to_author,
)
from academic_bot.sources.web_discovery import BROWSER_HEADERS, fetch_html

DESIGNATION_RE = re.compile(
    r"\b(?:"
    r"co[\-\s]?founder(?:\s*(?:&|and)\s*(?:ceo|cto|coo|cfo|president))?|"
    r"founder(?:\s*(?:&|and)\s*(?:ceo|cto|coo|cfo|president))?|"
    r"chief\s+(?:executive|technology|operating|financial|marketing|product|revenue|ai|data|medical|scientific)\s+officer|"
    r"ceo|cto|cfo|coo|cmo|cpo|cro|cio|ciso|"
    r"managing\s+(?:director|partner)|general\s+partner|partner|"
    r"president|vice\s+president|vp\s+(?:of\s+)?[A-Za-z&\s]{2,28}|"
    r"head\s+of\s+[A-Za-z&\s]{2,28}|"
    r"director\s+of\s+[A-Za-z&\s]{2,28}|"
    r"(?:senior|lead|staff|principal)\s+(?:engineer|scientist|architect|developer|designer|researcher)|"
    r"geschäftsführer(?:in)?|vorstand|prokurist|direktor(?:in)?"
    r")\b",
    re.IGNORECASE,
)

SOCIAL_PROFILE_HOSTS = ("linkedin.com/in/", "github.com/", "x.com/", "twitter.com/")


def _clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip(" |·-–—:,")


def _extract_profile_url(container: Tag) -> str:
    for a in container.find_all("a", href=True):
        href = a["href"].strip()
        low = href.lower()
        if any(host in low for host in SOCIAL_PROFILE_HOSTS):
            return href
    return ""


def _extract_designation(text: str, container: Tag) -> str:
    for cls_el in container.find_all(["p", "span", "div", "small"], class_=re.compile(r"title|role|position|designation|job|subtitle", re.I)):
        t = _clean_text(cls_el.get_text(" ", strip=True))
        if 2 <= len(t) <= 80:
            m = DESIGNATION_RE.search(t)
            if m:
                return t
    m = DESIGNATION_RE.search(text)
    if m:
        return _clean_text(m.group(0))
    return ""


def parse_company_team_page(
    html: str,
    page_url: str,
    company_name: str = "",
    company_website: str = "",
    business_category: str = "",
    location: str = "",
) -> list[BusinessContact]:
    """Extract leadership/team members, designations, public business emails, and profile URLs from a company page."""
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    host = (urlparse(page_url).hostname or "").lower()
    inferred_company = company_name or (host.replace("www.", "").split(".")[0].title() if host else "")
    inferred_site = company_website or (f"https://{host}" if host else "")

    results: list[BusinessContact] = []
    seen_names: set[str] = set()

    for el in soup.find_all(["div", "li", "article", "tr", "section"]):
        if not isinstance(el, Tag):
            continue
        text = el.get_text(" ", strip=True)
        if not text or len(text) > 900 or len(text) < 8:
            continue
        if el.name in ("div", "section") and el.find(["div", "li", "article"], class_=re.compile(r"team|member|person|card|leader|founder|profile", re.I)):
            continue

        name_candidate = ""
        for tag in el.find_all(["h2", "h3", "h4", "h5", "strong", "b"], limit=5):
            cand = _clean_text(tag.get_text(" ", strip=True))
            if _looks_like_person_name(cand):
                name_candidate = cand
                break
        if not name_candidate and el.name in ("li", "tr"):
            first_chunk = _clean_text(re.split(r"[,|\-–—\n]", text, maxsplit=1)[0])
            if _looks_like_person_name(first_chunk):
                name_candidate = first_chunk
        if not name_candidate:
            continue

        designation = _extract_designation(text, el)
        if not designation:
            continue

        norm = name_candidate.lower()
        if norm in seen_names:
            continue
        seen_names.add(norm)

        emails = extract_academic_emails(str(el))
        email = ""
        if len(emails) == 1:
            email = emails[0]
        elif len(emails) > 1:
            email = match_email_to_author(name_candidate, emails, total_authors=2)

        profile_url = _extract_profile_url(el)

        results.append(
            BusinessContact(
                full_name=name_candidate,
                designation=designation,
                company_name=inferred_company,
                business_category=business_category,
                business_email=email,
                profile_url=profile_url,
                company_website=inferred_site,
                location=location,
                source_url=page_url,
                source_type="company_website",
            )
        )

    return results


async def crawl_company_website(
    client: httpx.AsyncClient,
    website_url: str,
    company_name: str = "",
    business_category: str = "",
    location: str = "",
) -> list[BusinessContact]:
    """Politely crawl public leadership/about/contact pages of a company website."""
    if not website_url or not website_url.startswith("http"):
        return []
    base = website_url.rstrip("/") + "/"
    candidate_paths = [
        "",
        "team",
        "about",
        "about-us",
        "leadership",
        "founders",
        "company",
        "people",
        "contact",
        "impressum",
    ]
    urls = [urljoin(base, p) if p else website_url for p in candidate_paths]

    # Discover additional team/leadership links from homepage
    home_html = await fetch_html(client, website_url)
    if home_html:
        soup = BeautifulSoup(home_html, "lxml")
        base_host = (urlparse(website_url).hostname or "").lower()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            lbl = a.get_text(" ", strip=True).lower()
            full_u = urljoin(base, href)
            host = (urlparse(full_u).hostname or "").lower()
            if not full_u.startswith("http") or (base_host and base_host.split(".")[-2:] != host.split(".")[-2:]):
                continue
            if any(k in lbl or k in href.lower() for k in ("team", "leader", "founder", "about", "people", "company", "impressum")):
                if full_u not in urls:
                    urls.append(full_u)

    sem = asyncio.Semaphore(4)
    contacts: list[BusinessContact] = []

    async def _fetch_parse(u: str) -> list[BusinessContact]:
        async with sem:
            html = home_html if (u == website_url and home_html) else await fetch_html(client, u)
            if not html:
                return []
            return parse_company_team_page(
                html=html,
                page_url=u,
                company_name=company_name,
                company_website=website_url,
                business_category=business_category,
                location=location,
            )

    batches = await asyncio.gather(*[_fetch_parse(u) for u in urls[:8]], return_exceptions=True)
    for b in batches:
        if isinstance(b, list):
            contacts.extend(b)
    return contacts
