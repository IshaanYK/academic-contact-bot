from __future__ import annotations

import asyncio
import httpx
import pymupdf

from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    match_email_to_author,
)
from academic_bot.geo import email_matches_target_country, infer_country_from_host
from academic_bot.models import ResearcherContact
from academic_bot.sources.web_discovery import BROWSER_HEADERS


async def search_openreview_contacts(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_query: str = "",
    limit: int = 16,
) -> list[ResearcherContact]:
    """Search OpenReview forum submissions and extract page-1 US/EU academic emails."""
    term = " ".join(p.strip() for p in (research_field, institution_query) if p.strip())
    if not term:
        return []

    try:
        resp = await client.get(
            "https://api2.openreview.net/notes/search",
            params={"term": term, "source": "forum", "limit": limit},
            timeout=10.0,
        )
        if resp.status_code != 200:
            return []
        notes = resp.json().get("notes") or []
    except Exception:
        return []

    sem = asyncio.Semaphore(8)

    async def _inspect_note(note: dict) -> list[ResearcherContact]:
        content = note.get("content") or {}
        authors = (content.get("authors") or {}).get("value") or []
        pdf_val = (content.get("pdf") or {}).get("value") or ""
        forum_id = note.get("forum") or note.get("id") or ""
        if not authors or not pdf_val:
            return []
        pdf_url = pdf_val if pdf_val.startswith("http") else f"https://openreview.net{pdf_val}"
        source_url = f"https://openreview.net/forum?id={forum_id}" if forum_id else pdf_url

        async with sem:
            try:
                r = await client.get(pdf_url, headers=BROWSER_HEADERS, timeout=8.0, follow_redirects=True)
                if r.status_code != 200 or len(r.content) > 5_000_000 or r.content[:4] != b"%PDF":
                    return []
                pdf = pymupdf.open(stream=r.content, filetype="pdf")
                text = "\n".join(pdf[i].get_text("text") for i in range(min(2, len(pdf))))[:14_000]
                pdf.close()
            except Exception:
                return []

        emails = [
            e for e in extract_academic_emails(text)
            if email_matches_target_country(e, country_codes, allow_verified_org=False)
        ]
        if not emails:
            return []

        if institution_query.strip() and institution_query.lower() not in text[:4000].lower():
            # Also allow domain abbreviation match (e.g. mit.edu for MIT)
            q_low = institution_query.strip().lower()
            if not any(q_low in e.split("@", 1)[1] for e in emails):
                return []

        cat, lbl = classify_role(text[:4000])
        out: list[ResearcherContact] = []
        for idx, author in enumerate(authors):
            if not isinstance(author, str) or " " not in author:
                continue
            em = match_email_to_author(author, emails, total_authors=len(authors))
            if not em:
                continue
            dom = em.split("@", 1)[1]
            parts = dom.split(".")
            inst_short = ".".join(parts[-2:]) if len(parts) >= 2 else dom
            out.append(
                ResearcherContact(
                    name=author.strip(),
                    current_role=lbl or ("PhD Student / Lead Author" if idx == 0 else "Academic Researcher / Author"),
                    role_category=cat or ("PhD Student" if idx == 0 else "PhD Graduate in Academia"),
                    institution=institution_query.strip() or inst_short,
                    country=infer_country_from_host(dom),
                    research_area=research_field,
                    email=em,
                    source_url=source_url,
                    source_type="openreview",
                )
            )
        return out

    tasks = [asyncio.create_task(_inspect_note(n)) for n in notes[:12]]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=12.0)
    for p in pending:
        p.cancel()
    contacts: list[ResearcherContact] = []
    for dt in done:
        try:
            res = dt.result()
            if isinstance(res, list):
                contacts.extend(res)
        except Exception:
            pass
    return contacts
