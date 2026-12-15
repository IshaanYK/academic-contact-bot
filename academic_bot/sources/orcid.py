from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import re
import httpx

from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    is_valid_academic_email,
    match_email_to_author,
)
from academic_bot.geo import (
    COUNTRY_NAME_BY_CODE,
    COUNTRY_TLD_MAP,
    email_matches_target_country,
    is_us_or_eu_country,
)
from academic_bot.models import ResearcherContact

ORCID_ID_RE = re.compile(r"(\d{4}-\d{4}-\d{4}-\d{3}[\dX])")


@dataclass
class OrcidProfile:
    orcid_url: str
    full_name: str = ""
    email: str = ""
    role_category: str = ""
    current_role: str = ""
    institution: str = ""
    country: str = ""
    country_code: str = ""
    researcher_urls: list[str] = field(default_factory=list)


async def fetch_orcid_profile(client: httpx.AsyncClient, orcid_value: str) -> OrcidProfile | None:
    if not orcid_value:
        return None
    m = ORCID_ID_RE.search(orcid_value)
    if not m:
        return None
    orcid_id = m.group(1)
    orcid_url = f"https://orcid.org/{orcid_id}"
    try:
        resp = await client.get(
            f"https://pub.orcid.org/v3.0/{orcid_id}/record",
            headers={"Accept": "application/json", "User-Agent": "AcademicContactBot/0.1"},
            timeout=7.0,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None

    person = data.get("person") or {}
    name_obj = person.get("name") or {}
    given = ((name_obj.get("given-names") or {}).get("value") or "").strip()
    family = ((name_obj.get("family-name") or {}).get("value") or "").strip()
    full_name = f"{given} {family}".strip()

    emails_block = (person.get("emails") or {}).get("email") or []
    email = ""
    for item in emails_block:
        cand = (item.get("email") or "").strip().lower()
        if is_valid_academic_email(cand):
            email = cand
            break

    urls: list[str] = []
    for u in (person.get("researcher-urls") or {}).get("researcher-url") or []:
        val = ((u.get("url") or {}).get("value") or "").strip()
        if val.startswith("http"):
            urls.append(val)

    activities = data.get("activities-summary") or {}
    role_cat, role_lbl, inst, cc = "", "", "", ""

    def _scan_affiliations(section_name: str) -> tuple[str, str, str, str]:
        groups = (activities.get(section_name) or {}).get("affiliation-group") or []
        for g in groups:
            for s in g.get("summaries") or []:
                summary = s.get(f"{section_name[:-1]}-summary") or s.get("employment-summary") or s.get("education-summary") or {}
                if summary.get("end-date") is not None:
                    continue
                title = (summary.get("role-title") or "").strip()
                org_obj = summary.get("organization") or {}
                org = (org_obj.get("name") or "").strip()
                addr_cc = ((org_obj.get("address") or {}).get("country") or "").upper()
                cat, lbl = classify_role(title)
                if cat:
                    return cat, lbl, org, addr_cc
                if section_name == "educations" and any(k in title.lower() for k in ("phd", "ph.d", "doctor", "doctoral")):
                    return "PhD Student", "PhD Student", org, addr_cc
        for g in groups:
            for s in g.get("summaries") or []:
                summary = s.get(f"{section_name[:-1]}-summary") or s.get("employment-summary") or s.get("education-summary") or {}
                title = (summary.get("role-title") or "").strip()
                org_obj = summary.get("organization") or {}
                org = (org_obj.get("name") or "").strip()
                addr_cc = ((org_obj.get("address") or {}).get("country") or "").upper()
                if org:
                    cat, lbl = classify_role(title)
                    return (cat or "PhD Graduate in Academia"), (lbl or title or "Academic Researcher"), org, addr_cc
        return "", "", "", ""

    role_cat, role_lbl, inst, cc = _scan_affiliations("employments")
    if not role_cat:
        role_cat, role_lbl, inst, cc = _scan_affiliations("educations")

    return OrcidProfile(
        orcid_url=orcid_url,
        full_name=full_name,
        email=email,
        role_category=role_cat,
        current_role=role_lbl,
        institution=inst,
        country=COUNTRY_NAME_BY_CODE.get(cc, ""),
        country_code=cc,
        researcher_urls=urls,
    )


def _build_orcid_email_domain_clause(country_codes: list[str]) -> str:
    wildcards: list[str] = []
    if "US" in country_codes:
        wildcards.append("email:*.edu")
    for cc in country_codes:
        if cc == "US":
            continue
        for tld in COUNTRY_TLD_MAP.get(cc, [])[:1]:
            wildcards.append(f"email:*{tld}")
    if not wildcards:
        return "email:[* TO *]"
    # Keep Solr query concise (top 14 domain wildcards if querying all EU27)
    return "(" + " OR ".join(wildcards[:14]) + ")"


async def search_orcid_contacts(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_aliases: list[str] | None = None,
    rows: int = 120,
    phd_focus: bool = False,
) -> list[ResearcherContact]:
    """Query ORCID expanded-search with academic email filter and resolve US/EU roles in bulk."""
    clauses: list[str] = []
    if research_field.strip():
        clauses.append(f"({research_field.strip()})")
    if phd_focus:
        clauses.append("(PhD OR doctoral OR candidate)")
    if institution_aliases:
        inst_expr = " OR ".join(f'affiliation-org-name:"{a}"' for a in institution_aliases[:3])
        clauses.append(f"({inst_expr})")
    clauses.append(_build_orcid_email_domain_clause(country_codes))

    q = " AND ".join(clauses)
    try:
        resp = await client.get(
            "https://pub.orcid.org/v3.0/expanded-search/",
            params={"q": q, "rows": min(rows, 150)},
            headers={"Accept": "application/json", "User-Agent": "AcademicContactBot/0.1"},
            timeout=12.0,
        )
        if resp.status_code != 200:
            return []
        items = resp.json().get("expanded-result") or []
    except Exception:
        return []

    # Pre-filter items whose expanded-result already contains a target-country academic email
    candidates: list[tuple[str, str, str, list[str]]] = []
    for it in items:
        oid = it.get("orcid-id") or ""
        if not oid:
            continue
        given = (it.get("given-names") or "").strip()
        family = (it.get("family-names") or "").strip()
        full_name = f"{given} {family}".strip()
        if not full_name or " " not in full_name:
            continue
        raw_emails = it.get("email") or []
        valid_emails = [
            e.strip().lower()
            for e in raw_emails
            if isinstance(e, str) and is_valid_academic_email(e) and email_matches_target_country(e, country_codes)
        ]
        if not valid_emails:
            continue
        insts = [i for i in (it.get("institution-name") or []) if isinstance(i, str)]
        candidates.append((oid, full_name, valid_emails[0], insts))

    sem = asyncio.Semaphore(20)
    allowed_set = set(country_codes)
    inst_alias_low = [a.lower() for a in (institution_aliases or []) if a]

    async def _inspect(oid: str, fallback_name: str, fallback_email: str, fallback_insts: list[str]) -> ResearcherContact | None:
        async with sem:
            prof = await fetch_orcid_profile(client, oid)
            if not prof:
                return None
            # Strictly verify country_code from ORCID employment/education organization (prevents .edu in BD/etc.)
            if not prof.country_code or prof.country_code not in allowed_set or not is_us_or_eu_country(prof.country_code):
                return None

            email = prof.email if (prof.email and email_matches_target_country(prof.email, country_codes)) else fallback_email
            if not email:
                return None

            inst = prof.institution or (fallback_insts[0] if fallback_insts else "")
            if inst_alias_low:
                combined_inst = (inst + " " + " ".join(fallback_insts)).lower()
                if not any(a in combined_inst for a in inst_alias_low) and not any(
                    a in email.lower() for a in inst_alias_low if len(a) >= 3
                ):
                    return None

            return ResearcherContact(
                name=prof.full_name or fallback_name,
                current_role=prof.current_role or "Academic Researcher",
                role_category=prof.role_category or "PhD Graduate in Academia",
                institution=inst,
                country=prof.country,
                research_area=research_field,
                email=email,
                source_url=prof.orcid_url,
                source_type="orcid",
            )

    tasks = [
        asyncio.create_task(_inspect(oid, name, em, insts))
        for oid, name, em, insts in candidates[:95]
    ]
    if not tasks:
        return []
    done, pending = await asyncio.wait(tasks, timeout=14.0)
    for p in pending:
        p.cancel()
    out: list[ResearcherContact] = []
    for dt in done:
        try:
            r = dt.result()
            if isinstance(r, ResearcherContact):
                out.append(r)
        except Exception:
            pass
    return out
