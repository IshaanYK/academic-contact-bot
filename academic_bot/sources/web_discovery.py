from __future__ import annotations

import asyncio
import re
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup
import httpx
import pymupdf

from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    match_email_to_author,
    parse_academic_page,
)
from academic_bot.geo import COUNTRY_NAME_BY_CODE, COUNTRY_TLD_MAP, url_matches_us_or_eu
from academic_bot.models import ResearcherContact

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _unwrap_ddg_href(href: str) -> str:
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in (parsed.hostname or "") and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        uddg = qs.get("uddg", [])
        if uddg:
            return unquote(uddg[0])
    return href


async def ddg_html_search(
    client: httpx.AsyncClient,
    query: str,
    max_results: int = 8,
) -> list[tuple[str, str]]:
    try:
        resp = await client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query, "kl": "us-en"},
            headers=BROWSER_HEADERS,
            timeout=12.0,
            follow_redirects=True,
        )
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text, "lxml")
        out: list[tuple[str, str]] = []
        for a in soup.select(".result__a"):
            url = _unwrap_ddg_href(a.get("href") or "")
            title = a.get_text(" ", strip=True)
            if url.startswith("http") and url not in {u for _, u in out}:
                out.append((title, url))
            if len(out) >= max_results:
                break
        return out
    except Exception:
        return []


def _root_academic_host(host: str) -> str:
    parts = host.lower().split(".")
    # Strip common web prefixes like www., web., home.
    while len(parts) > 2 and parts[0] in ("www", "web", "home", "en", "portal"):
        parts = parts[1:]
    return ".".join(parts)


def build_academic_search_queries(
    research_field: str,
    country_codes: list[str],
    institution_query: str = "",
    institution_homepages: list[str] | None = None,
) -> list[str]:
    field_plain = research_field.strip()
    queries: list[str] = []

    if institution_homepages:
        for hp in institution_homepages[:2]:
            host = (urlparse(hp).hostname or "").lower()
            if host:
                root_host = _root_academic_host(host)
                queries.append(
                    f'site:{root_host} {field_plain} ("PhD student" OR "PhD candidate" OR "Postdoc" OR "Research Scholar" OR "People")'.strip()
                )
    if institution_query.strip():
        queries.append(
            f'"{institution_query.strip()}" {field_plain} ("PhD student" OR "Postdoc" OR "Research Scholar") email'.strip()
        )
    else:
        if "US" in country_codes:
            queries.append(
                f'site:.edu {field_plain} ("PhD student" OR "PhD candidate" OR "Postdoctoral" OR "Research Scholar")'.strip()
            )
        eu_codes = [c for c in country_codes if c != "US"]
        if eu_codes:
            if len(eu_codes) <= 3:
                for c in eu_codes:
                    cname = COUNTRY_NAME_BY_CODE.get(c, "")
                    tlds = COUNTRY_TLD_MAP.get(c, [])
                    site_expr = f"site:{tlds[0]}" if tlds else cname
                    queries.append(
                        f'{site_expr} {field_plain} ("PhD student" OR "Doctoral" OR "Postdoc" OR "Research Scholar")'.strip()
                    )
            else:
                queries.append(
                    f'{field_plain} (site:.de OR site:.fr OR site:.nl OR site:.it OR site:.se OR site:.es) ("PhD student" OR "Doctoral" OR "Postdoc" OR "Research Scholar")'.strip()
                )

    return queries[:4]


async def fetch_html(client: httpx.AsyncClient, url: str) -> str:
    try:
        resp = await client.get(
            url,
            headers=BROWSER_HEADERS,
            timeout=10.0,
            follow_redirects=True,
        )
        ctype = (resp.headers.get("content-type") or "").lower()
        if resp.status_code == 200 and ("html" in ctype or "text/plain" in ctype or not ctype):
            return resp.text[:450_000]
    except Exception:
        return ""
    return ""


async def fetch_arxiv_paper_emails(
    client: httpx.AsyncClient,
    arxiv_id: str,
    cache: dict[str, tuple[list[str], str]] | None = None,
    lock: asyncio.Lock | None = None,
) -> tuple[list[str], str]:
    """Return (extracted_emails, source_url) from arXiv HTML or PDF pages 1-2, cached by arxiv_id."""
    if not arxiv_id:
        return [], ""
    clean_id = re.sub(r"v\d+$", "", arxiv_id)
    if cache is not None:
        if lock:
            async with lock:
                if clean_id in cache:
                    return cache[clean_id]
        elif clean_id in cache:
            return cache[clean_id]

    html_url = f"https://arxiv.org/html/{clean_id}"
    html = await fetch_html(client, html_url)
    if html:
        emails = extract_academic_emails(html[:100_000])
        if emails:
            res = (emails, html_url)
            if cache is not None:
                if lock:
                    async with lock:
                        cache[clean_id] = res
                else:
                    cache[clean_id] = res
            return res

    pdf_url = f"https://arxiv.org/pdf/{clean_id}"
    abs_url = f"https://arxiv.org/abs/{clean_id}"
    try:
        resp = await client.get(pdf_url, headers=BROWSER_HEADERS, timeout=12.0, follow_redirects=True)
        if resp.status_code == 200 and len(resp.content) <= 6_000_000 and resp.content[:4] == b"%PDF":
            doc = pymupdf.open(stream=resp.content, filetype="pdf")
            pages_txt = [doc[p].get_text("text") for p in range(min(2, len(doc)))]
            doc.close()
            emails = extract_academic_emails("\n".join(pages_txt)[:18_000])
            res = (emails, abs_url)
            if cache is not None:
                if lock:
                    async with lock:
                        cache[clean_id] = res
                else:
                    cache[clean_id] = res
            return res
    except Exception:
        pass
    if cache is not None:
        if lock:
            async with lock:
                cache[clean_id] = ([], "")
        else:
            cache[clean_id] = ([], "")
    return [], ""


async def extract_arxiv_emails_for_author(
    client: httpx.AsyncClient,
    arxiv_id: str,
    author_name: str,
    total_authors: int,
    cache: dict[str, tuple[list[str], str]] | None = None,
    lock: asyncio.Lock | None = None,
) -> tuple[str, str]:
    """Return (email, source_url) from arXiv HTML or PDF pages 1-2."""
    emails, source_url = await fetch_arxiv_paper_emails(client, arxiv_id, cache=cache, lock=lock)
    if emails:
        matched = match_email_to_author(author_name, emails, total_authors=total_authors)
        if matched:
            return matched, source_url
    return "", ""


async def probe_institution_people_pages(
    client: httpx.AsyncClient,
    homepage_url: str,
    institution_name: str,
    country: str,
    research_field: str,
) -> list[ResearcherContact]:
    if not homepage_url:
        return []
    candidates: list[str] = [
        urljoin(homepage_url.rstrip("/") + "/", path)
        for path in ("people", "team", "members", "students", "phd-students", "researchers", "faculty", "en/people", "en/team")
    ]
    home_html = await fetch_html(client, homepage_url)
    if home_html:
        soup = BeautifulSoup(home_html, "lxml")
        base_host = (urlparse(homepage_url).hostname or "").lower()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            label = a.get_text(" ", strip=True).lower()
            full_u = urljoin(homepage_url, href)
            host = (urlparse(full_u).hostname or "").lower()
            if not full_u.startswith("http") or (base_host and base_host.split(".")[-2:] != host.split(".")[-2:]):
                continue
            if any(k in label or k in href.lower() for k in ("people", "team", "member", "faculty", "researcher", "phd", "doctoral", "staff", "directory")):
                if full_u not in candidates:
                    candidates.append(full_u)

    contacts: list[ResearcherContact] = []
    sem = asyncio.Semaphore(5)

    async def _grab(u: str) -> list[ResearcherContact]:
        async with sem:
            html = await fetch_html(client, u)
            if not html:
                return []
            return parse_academic_page(
                html=html,
                page_url=u,
                default_institution=institution_name,
                default_country=country,
                research_field_hint=research_field,
            )

    batches = await asyncio.gather(*[_grab(u) for u in candidates[:10]], return_exceptions=True)
    for b in batches:
        if isinstance(b, list):
            contacts.extend(b)
    return contacts


async def enrich_person_from_web(
    client: httpx.AsyncClient,
    name: str,
    institution: str,
    country: str,
    country_codes: list[str],
    research_area: str,
) -> tuple[str, str, str, str]:
    """Search DDG HTML for a researcher's university/personal page and extract (email, role_cat, role_lbl, source_url)."""
    query = f'"{name}" "{institution}" email'
    hits = await ddg_html_search(client, query, max_results=4)
    for _, url in hits:
        if not url_matches_us_or_eu(url, country_codes) and "github.io" not in url and "scholar.google" not in url:
            continue
        html = await fetch_html(client, url)
        if not html:
            continue
        emails = extract_academic_emails(html)
        matched_email = match_email_to_author(name, emails, total_authors=2) if emails else ""
        cat, lbl = classify_role(html[:12_000])
        if matched_email or cat:
            return matched_email, cat, lbl, url
    return "", "", "", ""
