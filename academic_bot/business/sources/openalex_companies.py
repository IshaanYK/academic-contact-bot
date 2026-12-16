from __future__ import annotations

import asyncio
import httpx

from academic_bot.business.models import BusinessContact
from academic_bot.extractors import extract_academic_emails, match_email_to_author
from academic_bot.sources.openalex import OPENALEX_HEADERS, _extract_arxiv_id
from academic_bot.sources.orcid import fetch_orcid_profile
from academic_bot.sources.web_discovery import fetch_arxiv_paper_emails


async def search_openalex_company_leads(
    client: httpx.AsyncClient,
    query_terms: str,
    country_code: str = "",
    company_name: str = "",
    business_category: str = "",
    location_hint: str = "",
) -> tuple[list[BusinessContact], list[dict]]:
    """Use OpenAlex type:company entities + corporate publications to discover real companies & R&D/leadership leads."""
    discovered_companies: list[dict] = []
    contacts: list[BusinessContact] = []

    inst_filters = ["type:company"]
    if country_code and len(country_code) == 2:
        inst_filters.append(f"country_code:{country_code.upper()}")

    inst_ids: list[str] = []
    inst_homepages: dict[str, str] = {}
    search_inst_q = (company_name or query_terms).strip()
    if search_inst_q:
        try:
            r = await client.get(
                "https://api.openalex.org/institutions",
                params={"search": search_inst_q, "filter": ",".join(inst_filters), "per-page": 10},
                headers=OPENALEX_HEADERS,
                timeout=10.0,
            )
            if r.status_code == 200:
                for it in r.json().get("results", []):
                    iid = (it.get("id") or "").rsplit("/", 1)[-1]
                    hp = (it.get("homepage_url") or "").strip()
                    name = (it.get("display_name") or "").strip()
                    cc = (it.get("country_code") or "").strip()
                    if iid:
                        inst_ids.append(iid)
                    if name and hp:
                        inst_homepages[name.lower()] = hp
                        discovered_companies.append(
                            {
                                "company_name": name,
                                "website": hp,
                                "category": business_category or "SaaS and Technology",
                                "location": location_hint or cc,
                            }
                        )
        except Exception:
            pass

    # Query recent corporate-affiliated open-access / arXiv works for corporate researcher/executive emails
    work_filters = ["publication_year:2023-2026", "authorships.institutions.type:company"]
    if inst_ids and company_name.strip():
        work_filters.append(f"authorships.institutions.id:{'|'.join(inst_ids[:5])}")
    elif country_code and len(country_code) == 2:
        work_filters.append(f"authorships.institutions.country_code:{country_code.upper()}")

    params: dict[str, str | int] = {
        "filter": ",".join(work_filters),
        "per-page": 15,
        "sort": "relevance_score:desc" if query_terms.strip() else "publication_date:desc",
    }
    if query_terms.strip():
        params["search"] = query_terms.strip()

    try:
        rw = await client.get("https://api.openalex.org/works", params=params, headers=OPENALEX_HEADERS, timeout=12.0)
        works = rw.json().get("results", []) if rw.status_code == 200 else []
    except Exception:
        works = []

    arxiv_cache: dict[str, tuple[list[str], str]] = {}
    arxiv_lock = asyncio.Lock()
    sem = asyncio.Semaphore(8)

    async def _extract_work_authors(work: dict) -> list[BusinessContact]:
        aid = _extract_arxiv_id(work)
        ax_emails: list[str] = []
        ax_url = ""
        if aid:
            async with sem:
                ax_emails, ax_url = await fetch_arxiv_paper_emails(client, aid, cache=arxiv_cache, lock=arxiv_lock)

        work_url = (work.get("primary_location") or {}).get("landing_page_url") or work.get("doi") or ""
        out: list[BusinessContact] = []
        authorships = work.get("authorships") or []

        for auth in authorships:
            comp_inst = None
            for inst in auth.get("institutions") or []:
                if (inst.get("type") or "").lower() == "company":
                    if country_code and len(country_code) == 2 and (inst.get("country_code") or "").upper() != country_code.upper():
                        continue
                    comp_inst = inst
                    break
            if not comp_inst:
                continue

            name = ((auth.get("author") or {}).get("display_name") or "").strip()
            if not name or " " not in name:
                continue
            cname = (comp_inst.get("display_name") or "").strip()
            cc = (comp_inst.get("country_code") or "").strip()
            raw_aff = " ".join(auth.get("raw_affiliation_strings") or [])

            emails = extract_academic_emails(raw_aff)
            email = match_email_to_author(name, emails, total_authors=len(authorships)) if emails else ""
            src_url = ax_url or work_url

            if not email and ax_emails:
                email = match_email_to_author(name, ax_emails, total_authors=len(authorships))
                if email:
                    src_url = ax_url

            orcid = ((auth.get("author") or {}).get("orcid") or "").strip()
            prof_url = orcid
            designation = "R&D / Technical Lead"
            if not email and orcid:
                async with sem:
                    prof = await fetch_orcid_profile(client, orcid)
                    if prof:
                        if prof.email:
                            email = prof.email
                            src_url = prof.orcid_url
                        if prof.current_role:
                            designation = prof.current_role

            out.append(
                BusinessContact(
                    full_name=name,
                    designation=designation,
                    company_name=cname,
                    business_category=business_category or "SaaS and Technology",
                    business_email=email,
                    profile_url=prof_url,
                    company_website=inst_homepages.get(cname.lower(), ""),
                    location=location_hint or cc,
                    source_url=src_url or orcid,
                    source_type="openalex_company",
                )
            )
        return out

    batches = await asyncio.gather(*[_extract_work_authors(w) for w in works[:10]], return_exceptions=True)
    for b in batches:
        if isinstance(b, list):
            contacts.extend(b)

    return contacts, discovered_companies
