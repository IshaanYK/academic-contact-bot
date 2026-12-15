from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET
import httpx
import pymupdf

from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    match_email_to_author,
)
from academic_bot.geo import COUNTRY_NAME_BY_CODE, email_matches_target_country, infer_country_from_host, url_matches_us_or_eu
from academic_bot.models import ResearcherContact
from academic_bot.sources.web_discovery import BROWSER_HEADERS, fetch_html

ATOM_NS = {"a": "http://www.w3.org/2005/Atom"}


def _institution_from_domain(domain: str) -> str:
    parts = domain.lower().split(".")
    # e.g. cs.stanford.edu -> stanford.edu; in.tum.de -> tum.de
    if len(parts) >= 2:
        root = ".".join(parts[-2:])
        if root in ("ac.at", "ac.be", "ac.cy", "edu.pl", "edu.mt") and len(parts) >= 3:
            root = ".".join(parts[-3:])
        return root
    return domain


async def _parse_arxiv_entry(
    client: httpx.AsyncClient,
    entry: ET.Element,
    research_field: str,
    country_codes: list[str],
    institution_query: str,
    sem: asyncio.Semaphore,
) -> list[ResearcherContact]:
    async with sem:
        id_el = entry.find("a:id", ATOM_NS)
        if id_el is None or not id_el.text:
            return []
        m = re.search(r"(\d{4}\.\d{4,5})", id_el.text)
        if not m:
            return []
        arxiv_id = m.group(1)
        abs_url = f"https://arxiv.org/abs/{arxiv_id}"
        html_url = f"https://arxiv.org/html/{arxiv_id}"
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"

        authors = [
            re.sub(r"^(?:and|&)\s+", "", a.find("a:name", ATOM_NS).text.strip(), flags=re.IGNORECASE).strip()
            for a in entry.findall("a:author", ATOM_NS)
            if a.find("a:name", ATOM_NS) is not None and a.find("a:name", ATOM_NS).text
        ]
        authors = [a for a in authors if a and " " in a]
        if not authors:
            return []

        source_url = abs_url
        emails: list[str] = []
        header_text = ""

        # Check HTML first, but ONLY accept HTML if real academic emails are extracted (ignore CSS @media!)
        html = await fetch_html(client, html_url)
        if html:
            header_text = html[:100_000]
            emails = extract_academic_emails(header_text)
            if emails:
                source_url = html_url

        if not emails:
            try:
                resp = await client.get(pdf_url, headers=BROWSER_HEADERS, timeout=12.0, follow_redirects=True)
                if resp.status_code == 200 and len(resp.content) <= 6_000_000 and resp.content[:4] == b"%PDF":
                    doc = pymupdf.open(stream=resp.content, filetype="pdf")
                    # Check first 2 pages (some papers put author emails/footnotes on page 1 or 2, or acknowledgments)
                    pages_txt = []
                    for p_idx in range(min(2, len(doc))):
                        pages_txt.append(doc[p_idx].get_text("text"))
                    doc.close()
                    header_text = "\n".join(pages_txt)[:18_000]
                    emails = extract_academic_emails(header_text)
                    source_url = abs_url
            except Exception:
                return []

        if not emails:
            return []

        # Keep only emails whose academic domain matches US / EU27 target countries
        target_emails = [
            e for e in emails
            if email_matches_target_country(e, country_codes)
        ]
        if not target_emails:
            return []

        contacts: list[ResearcherContact] = []
        for idx, author in enumerate(authors):
            email = match_email_to_author(author, target_emails, total_authors=len(authors))
            if not email:
                continue
            domain = email.split("@", 1)[1]
            country = infer_country_from_host(domain)
            inst = _institution_from_domain(domain)
            if institution_query.strip():
                q_low = institution_query.strip().lower()
                # Check against institution name, domain, or first-page affiliation text
                if (
                    q_low not in inst.lower()
                    and q_low not in header_text[:4000].lower()
                ):
                    continue

            cat, lbl = classify_role(header_text[:4000])
            if not cat:
                cat = "PhD Student" if idx == 0 else "PhD Graduate in Academia"
                lbl = "PhD Student / Lead Author" if idx == 0 else "Academic Researcher / Author"

            contacts.append(
                ResearcherContact(
                    name=author,
                    current_role=lbl,
                    role_category=cat,
                    institution=inst,
                    country=country,
                    research_area=research_field,
                    email=email,
                    source_url=source_url,
                    source_type="arxiv",
                )
            )
        return contacts


async def search_arxiv_contacts(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_aliases: list[str] | None = None,
    max_papers: int = 50,
) -> list[ResearcherContact]:
    terms: list[str] = []
    for word in re.findall(r"[A-Za-z0-9\-]{2,}", research_field)[:5]:
        terms.append(f"all:{word}")
    if institution_aliases:
        # Prefer short acronym or city word rather than generic "Technology" / "University"
        skip_words = {"university", "institute", "technology", "college", "technical", "school", "of", "the"}
        chosen = ""
        for alias in institution_aliases:
            cand_words = [w for w in re.findall(r"[A-Za-z0-9]{2,}", alias) if w.lower() not in skip_words]
            if cand_words:
                chosen = cand_words[-1]
                break
        if chosen:
            terms.append(f"all:{chosen}")
    elif len(country_codes) <= 3:
        c_names = [COUNTRY_NAME_BY_CODE.get(c, "") for c in country_codes if c != "US"]
        if c_names:
            terms.append(f"all:{c_names[0]}")
    if not terms:
        return []

    query = " AND ".join(terms)
    try:
        resp = await client.get(
            "https://export.arxiv.org/api/query",
            params={
                "search_query": query,
                "max_results": max_papers,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
            },
            timeout=12.0,
        )
        if resp.status_code != 200:
            return []
        root = ET.fromstring(resp.text)
    except Exception:
        return []

    entries = root.findall("a:entry", ATOM_NS)
    sem = asyncio.Semaphore(18)
    inst_q = institution_aliases[0] if institution_aliases else ""
    tasks = [
        asyncio.create_task(_parse_arxiv_entry(client, e, research_field, country_codes, inst_q, sem))
        for e in entries
    ]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=18.0)
    for p in pending:
        p.cancel()
    out: list[ResearcherContact] = []
    for dt in done:
        try:
            b = dt.result()
            if isinstance(b, list):
                out.extend(b)
        except Exception:
            pass
    return out
