from __future__ import annotations

import httpx

from academic_bot.extractors import classify_role, extract_academic_emails, match_email_to_author
from academic_bot.geo import COUNTRY_NAME_BY_CODE, email_matches_target_country, is_us_or_eu_country
from academic_bot.models import ResearcherContact


def _infer_country_from_affiliation(aff: str, allowed_codes: list[str]) -> tuple[str, str]:
    low = aff.lower()
    if any(bad in low for bad in (".edu.cn", ".edu.au", ".ac.uk", ".ac.in", ".ac.jp", "china", "india", "united kingdom", "canada", "australia")):
        return "", ""
    if any(k in low for k in ("united states", "usa", "u.s.a")) or (
        ".edu" in low and ".edu." not in low
    ) or any(
        state in aff for state in (", MA", ", CA", ", NY", ", TX", ", IL", ", WA", ", PA", ", NJ", ", MI", ", GA")
    ):
        if "US" in allowed_codes:
            return "US", "United States"
    for code in allowed_codes:
        if code == "US":
            continue
        name = COUNTRY_NAME_BY_CODE.get(code, "")
        if name and name.lower() in low:
            return code, name
    return "", ""


async def search_europepmc(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_query: str = "",
    page_size: int = 45,
) -> list[ResearcherContact]:
    parts = []
    if research_field.strip():
        parts.append(f"({research_field.strip()})")
    if institution_query.strip():
        parts.append(f'AFF:"{institution_query.strip()}"')
    query = " AND ".join(parts) if parts else "research"

    try:
        resp = await client.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={
                "query": query,
                "resultType": "core",
                "pageSize": min(max(page_size, 5), 25),
                "format": "json",
                "sort": "P_PDATE_D desc",
            },
            timeout=15.0,
        )
        if resp.status_code != 200:
            return []
        articles = (resp.json().get("resultList") or {}).get("result") or []
    except Exception:
        return []

    contacts: list[ResearcherContact] = []
    seen: set[tuple[str, str]] = set()

    for art in articles:
        src = art.get("source") or "MED"
        art_id = art.get("id") or art.get("pmid") or art.get("pmcid") or ""
        if not art_id:
            continue
        source_url = f"https://europepmc.org/article/{src}/{art_id}"
        authors = (art.get("authorList") or {}).get("author") or []
        total_authors = max(len(authors), 1)

        for au in authors:
            full_name = (au.get("fullName") or "").strip()
            if not full_name:
                first = (au.get("firstName") or "").strip()
                last = (au.get("lastName") or "").strip()
                full_name = f"{first} {last}".strip()
            if not full_name or " " not in full_name:
                continue

            affs = (au.get("authorAffiliationDetailsList") or {}).get("authorAffiliation") or []
            aff_texts = [a.get("affiliation", "") for a in affs if a.get("affiliation")]
            if not aff_texts and au.get("affiliation"):
                aff_texts = [au["affiliation"]]
            aff_joined = " ; ".join(aff_texts)
            if not aff_joined:
                continue

            if institution_query.strip() and institution_query.lower() not in aff_joined.lower():
                continue

            cc, country_name = _infer_country_from_affiliation(aff_joined, country_codes)
            if not cc or not is_us_or_eu_country(cc):
                continue

            emails = extract_academic_emails(aff_joined)
            email = match_email_to_author(full_name, emails, total_authors=total_authors) if emails else ""
            if not email or not email_matches_target_country(email, country_codes, allow_verified_org=True):
                continue

            cat, lbl = classify_role(aff_joined)
            if not cat:
                cat = "PhD Graduate in Academia"
                lbl = "Academic Researcher / Author"

            inst_short = aff_texts[0].split(",")[0].strip()[:90]
            key = (full_name.lower(), inst_short.lower())
            if key in seen:
                continue
            seen.add(key)

            contacts.append(
                ResearcherContact(
                    name=full_name,
                    current_role=lbl,
                    role_category=cat,
                    institution=inst_short,
                    country=country_name,
                    research_area=research_field or (art.get("journalTitle") or ""),
                    email=email,
                    source_url=source_url,
                    source_type="europepmc",
                )
            )
    return contacts
