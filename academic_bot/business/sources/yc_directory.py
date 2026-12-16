from __future__ import annotations

import asyncio
import re
import time
from bs4 import BeautifulSoup
import httpx

from academic_bot.business.models import BusinessContact
from academic_bot.extractors import _looks_like_person_name

_YC_CACHE: list[dict] = []
_YC_CACHE_TS: float = 0.0
_YC_LOCK = asyncio.Lock()

STATE_ABBR = {
    "california": "ca",
    "new york": "ny",
    "texas": "tx",
    "massachusetts": "ma",
    "washington": "wa",
    "florida": "fl",
    "illinois": "il",
}


async def _load_yc_companies(client: httpx.AsyncClient) -> list[dict]:
    global _YC_CACHE, _YC_CACHE_TS
    async with _YC_LOCK:
        if _YC_CACHE and (time.time() - _YC_CACHE_TS) < 3600:
            return _YC_CACHE
        try:
            r = await client.get("https://yc-oss.github.io/api/companies/all.json", timeout=15.0)
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list):
                    _YC_CACHE = data
                    _YC_CACHE_TS = time.time()
                    return _YC_CACHE
        except Exception:
            pass
    return _YC_CACHE


def _size_matches(team_size: int | None, size_filter: str) -> bool:
    if not size_filter or team_size is None:
        return True
    try:
        if size_filter.endswith("+"):
            return team_size >= int(size_filter[:-1])
        lo, hi = size_filter.split("-", 1)
        return int(lo) <= team_size <= int(hi)
    except Exception:
        return True


def _parse_yc_founders_html(
    html: str,
    yc_url: str,
    company_name: str,
    website: str,
    category: str,
    location: str,
) -> list[BusinessContact]:
    soup = BeautifulSoup(html, "lxml")
    contacts: list[BusinessContact] = []
    seen: set[str] = set()

    for card in soup.select(".ycdc-card-new"):
        text = card.get_text(" ", strip=True)
        name = ""
        founder_links = [a for a in card.find_all("a", href=True) if "/founders/" in a["href"]]
        if not founder_links:
            # Skip non-founder cards (e.g. company overview logo card)
            continue
        for a in founder_links:
            cand = re.sub(r"\s+", " ", a.get_text(" ", strip=True)).strip()
            if _looks_like_person_name(cand):
                name = cand
                break
        if not name:
            img = card.find("img", alt=True)
            cand_alt = (img.get("alt") or "").strip() if img else ""
            if cand_alt and cand_alt.lower() != company_name.lower() and _looks_like_person_name(cand_alt):
                name = cand_alt
        if not name or name.lower() == company_name.lower():
            continue
        low = name.lower()
        if low in seen:
            continue
        seen.add(low)

        designation = "Co-Founder"
        for title_kw in ("CEO", "CTO", "COO", "CFO", "Chief", "President", "Co-Founder", "Founder"):
            if title_kw.lower() in text.lower():
                designation = f"Founder / {title_kw}" if title_kw not in ("Founder", "Co-Founder") else title_kw
                break

        profile_url = ""
        for a in card.find_all("a", href=True):
            href = a["href"].strip()
            if "linkedin.com/in/" in href.lower():
                profile_url = href
                break
            if not profile_url and any(h in href.lower() for h in ("twitter.com/", "x.com/", "github.com/")):
                profile_url = href

        contacts.append(
            BusinessContact(
                full_name=name,
                designation=designation,
                company_name=company_name,
                business_category=category,
                business_email="",
                profile_url=profile_url,
                company_website=website,
                location=location,
                source_url=yc_url,
                source_type="yc_directory",
            )
        )
    return contacts


async def search_yc_companies_and_founders(
    client: httpx.AsyncClient,
    industry: str = "",
    subcategory: str = "",
    keywords: str = "",
    country: str = "",
    state: str = "",
    city: str = "",
    company_name: str = "",
    company_size: str = "",
    max_companies: int = 24,
) -> tuple[list[BusinessContact], list[dict]]:
    companies = await _load_yc_companies(client)
    if not companies:
        return [], []

    kw_tokens = [
        t.lower()
        for t in re.findall(r"[A-Za-z0-9\-]{2,}", f"{subcategory} {keywords}")
        if t.lower() not in ("startups", "startup", "company", "companies", "business")
    ]
    ind_low = industry.strip().lower()
    if ind_low in ("startups", "saas and technology", "business"):
        ind_tokens: list[str] = []
    else:
        ind_tokens = [t for t in re.findall(r"[a-z]{3,}", ind_low) if t not in ("and", "the")]

    st_low = state.strip().lower()
    st_abbr = STATE_ABBR.get(st_low, "")
    city_low = city.strip().lower()
    co_low = country.strip().lower()
    if co_low in ("united states", "us"):
        co_tokens = ["usa", "united states", ", ca", ", ny", ", ma", ", tx", ", wa"]
    else:
        co_tokens = [co_low] if co_low else []
    cname_low = company_name.strip().lower()

    matched: list[dict] = []
    for c in companies:
        name = (c.get("name") or "").strip()
        web = (c.get("website") or "").strip()
        if not name or not web:
            continue
        if cname_low and cname_low not in name.lower() and cname_low not in web.lower():
            continue
        if not _size_matches(c.get("team_size"), company_size):
            continue

        loc_str = (c.get("all_locations") or "").lower()
        if city_low and city_low not in loc_str:
            continue
        if st_low:
            if st_low not in loc_str and not (st_abbr and re.search(rf"\b{st_abbr}\b", loc_str)):
                continue
        if co_tokens and not any(ct in loc_str for ct in co_tokens):
            continue

        blob = " ".join(
            [
                name,
                c.get("one_liner") or "",
                c.get("long_description") or "",
                c.get("industry") or "",
                c.get("subindustry") or "",
                " ".join(c.get("industries") or []),
                " ".join(c.get("tags") or []),
            ]
        ).lower()

        if ind_tokens and not any(it in blob for it in ind_tokens):
            continue
        if kw_tokens and not all(re.search(rf"\b{re.escape(kt)}\b", blob) if len(kt) <= 3 else kt in blob for kt in kw_tokens[:3]):
            continue

        matched.append(c)

    # Prefer active companies & newer batches
    matched.sort(key=lambda x: (0 if x.get("status") == "Active" else 1, -(x.get("launched_at") or 0)))
    selected = matched[:max_companies]

    discovered_companies: list[dict] = [
        {
            "company_name": c["name"],
            "website": c["website"],
            "category": industry or c.get("industry") or "Startups",
            "location": c.get("all_locations") or "",
        }
        for c in selected
    ]

    sem = asyncio.Semaphore(10)
    contacts: list[BusinessContact] = []

    async def _fetch_yc_page(comp: dict) -> list[BusinessContact]:
        yc_url = comp.get("url") or ""
        if not yc_url:
            return []
        async with sem:
            try:
                r = await client.get(
                    yc_url,
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0.0.0 Safari/537.36"},
                    timeout=8.0,
                    follow_redirects=True,
                )
                if r.status_code != 200:
                    return []
                return _parse_yc_founders_html(
                    html=r.text,
                    yc_url=yc_url,
                    company_name=comp["name"],
                    website=comp["website"],
                    category=industry or comp.get("industry") or "Startups",
                    location=comp.get("all_locations") or "",
                )
            except Exception:
                return []

    tasks = [asyncio.create_task(_fetch_yc_page(c)) for c in selected[:18]]
    if tasks:
        done, pend = await asyncio.wait(tasks, timeout=14.0)
        for p in pend:
            p.cancel()
        for dt in done:
            try:
                res = dt.result()
                if isinstance(res, list):
                    contacts.extend(res)
            except Exception:
                pass

    return contacts, discovered_companies
