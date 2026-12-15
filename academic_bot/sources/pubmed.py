from __future__ import annotations

import xml.etree.ElementTree as ET
import httpx

from academic_bot.extractors import classify_role, extract_academic_emails, match_email_to_author
from academic_bot.geo import COUNTRY_NAME_BY_CODE, email_matches_target_country, is_us_or_eu_country
from academic_bot.models import ResearcherContact


def _infer_country(aff: str, allowed_codes: list[str]) -> tuple[str, str]:
    low = aff.lower()
    if any(bad in low for bad in (".edu.cn", ".edu.au", ".ac.uk", ".ac.in", ".ac.jp", "china", "beijing", "shanghai", "india", "united kingdom", "canada", "australia")):
        return "", ""
    if any(k in low for k in ("united states", "usa", "u.s.a")) or (
        ".edu" in low and ".edu." not in low
    ) or any(
        st in aff for st in (", MA", ", CA", ", NY", ", TX", ", IL", ", WA", ", PA", ", NJ", ", MI", ", MD", ", NC")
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


async def search_pubmed_contacts(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_query: str = "",
    retmax: int = 100,
) -> list[ResearcherContact]:
    parts: list[str] = []
    if research_field.strip():
        parts.append(f"({research_field.strip()})")
    if institution_query.strip():
        parts.append(f"({institution_query.strip()}[Affiliation])")
    if not parts:
        return []
    term = " AND ".join(parts)

    try:
        es = await client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
            params={"db": "pubmed", "term": term, "retmode": "json", "retmax": retmax, "sort": "pub+date"},
            timeout=10.0,
        )
        if es.status_code != 200:
            return []
        pmids = (es.json().get("esearchresult") or {}).get("idlist") or []
        if not pmids:
            return []

        ef = await client.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
            params={"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"},
            timeout=12.0,
        )
        if ef.status_code != 200:
            return []
        root = ET.fromstring(ef.text)
    except Exception:
        return []

    contacts: list[ResearcherContact] = []
    seen: set[tuple[str, str]] = set()

    for article in root.findall(".//PubmedArticle"):
        pmid_el = article.find(".//MedlineCitation/PMID")
        pmid = pmid_el.text.strip() if pmid_el is not None and pmid_el.text else ""
        if not pmid:
            continue
        source_url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        authors = article.findall(".//AuthorList/Author")
        total_authors = max(len(authors), 1)

        for au in authors:
            fore = (au.findtext("ForeName") or "").strip()
            last = (au.findtext("LastName") or "").strip()
            full_name = f"{fore} {last}".strip()
            if not full_name or " " not in full_name:
                continue

            affs = [a.text.strip() for a in au.findall(".//AffiliationInfo/Affiliation") if a.text]
            aff_joined = " ; ".join(affs)
            if not aff_joined:
                continue
            if institution_query.strip() and institution_query.lower() not in aff_joined.lower():
                continue

            cc, country_name = _infer_country(aff_joined, country_codes)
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

            inst_short = affs[0].split(",")[0].strip()[:95]
            key = (full_name.lower(), cc)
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
                    research_area=research_field,
                    email=email,
                    source_url=source_url,
                    source_type="pubmed",
                )
            )

    return contacts
