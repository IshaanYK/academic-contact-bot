from __future__ import annotations

import asyncio
import httpx
import pymupdf

from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    match_email_to_author,
)
from academic_bot.geo import EU27_CODES, email_matches_target_country, infer_country_from_host
from academic_bot.models import ResearcherContact
from academic_bot.sources.web_discovery import BROWSER_HEADERS


async def search_hal_contacts(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_query: str = "",
    rows: int = 12,
) -> list[ResearcherContact]:
    """Query HAL open archive (major EU research paper repository) and extract page-1 emails."""
    if not any(c in EU27_CODES for c in country_codes):
        return []
    parts = [p.strip() for p in (research_field, institution_query) if p.strip()]
    if not parts:
        return []
    q = " ".join(parts)

    try:
        resp = await client.get(
            "https://api.archives-ouvertes.fr/search/",
            params={
                "q": q,
                "fq": "fileMain_s:[* TO *]",
                "fl": "title_s,authFullName_s,uri_s,fileMain_s",
                "rows": rows,
                "sort": "submittedDate_tdate desc",
                "wt": "json",
            },
            timeout=10.0,
        )
        if resp.status_code != 200:
            return []
        docs = (resp.json().get("response") or {}).get("docs") or []
    except Exception:
        return []

    sem = asyncio.Semaphore(5)

    async def _inspect_doc(doc: dict) -> list[ResearcherContact]:
        pdf_url = doc.get("fileMain_s") or ""
        uri_s = doc.get("uri_s") or pdf_url
        authors = doc.get("authFullName_s") or []
        if not pdf_url or not authors:
            return []
        async with sem:
            try:
                r = await client.get(pdf_url, headers=BROWSER_HEADERS, timeout=9.0, follow_redirects=True)
                if r.status_code != 200 or len(r.content) > 5_000_000 or r.content[:4] != b"%PDF":
                    return []
                pdf = pymupdf.open(stream=r.content, filetype="pdf")
                text = "\n".join(pdf[i].get_text("text") for i in range(min(2, len(pdf))))[:14_000]
                pdf.close()
            except Exception:
                return []

        emails = [
            e for e in extract_academic_emails(text)
            if email_matches_target_country(e, country_codes, allow_verified_org=True)
        ]
        if not emails:
            return []

        out: list[ResearcherContact] = []
        cat, lbl = classify_role(text[:4000])
        for idx, author in enumerate(authors):
            em = match_email_to_author(author, emails, total_authors=len(authors))
            if not em:
                continue
            dom = em.split("@", 1)[1]
            out.append(
                ResearcherContact(
                    name=author,
                    current_role=lbl or ("PhD Student / Lead Author" if idx == 0 else "Academic Researcher / Author"),
                    role_category=cat or ("PhD Student" if idx == 0 else "PhD Graduate in Academia"),
                    institution=institution_query.strip() or dom,
                    country=infer_country_from_host(dom),
                    research_area=research_field,
                    email=em,
                    source_url=uri_s,
                    source_type="hal",
                )
            )
        return out

    batches = await asyncio.gather(*[_inspect_doc(d) for d in docs[:rows]], return_exceptions=True)
    contacts: list[ResearcherContact] = []
    for b in batches:
        if isinstance(b, list):
            contacts.extend(b)
    return contacts
