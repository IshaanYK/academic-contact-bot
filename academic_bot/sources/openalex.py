from __future__ import annotations

from dataclasses import dataclass, field
import re
import httpx

from academic_bot.extractors import classify_role, extract_academic_emails, match_email_to_author
from academic_bot.geo import country_name_from_code, is_us_or_eu_country

OPENALEX_HEADERS = {
    "User-Agent": "AcademicContactBot/0.1 (mailto:research-bot@localhost)",
}

INSTITUTION_ALIAS_MAP: dict[str, list[str]] = {
    "mit": ["Massachusetts Institute of Technology"],
    "cmu": ["Carnegie Mellon University"],
    "nyu": ["New York University"],
    "upenn": ["University of Pennsylvania"],
    "uiuc": ["University of Illinois Urbana-Champaign"],
    "caltech": ["California Institute of Technology"],
    "georgia tech": ["Georgia Institute of Technology"],
    "ucla": ["University of California, Los Angeles"],
    "ucsd": ["University of California, San Diego"],
    "uc berkeley": ["University of California, Berkeley"],
    "tu munich": ["Technical University of Munich", "TUM"],
    "tum": ["Technical University of Munich"],
    "lmu": ["Ludwig-Maximilians-Universität München"],
    "lmu munich": ["Ludwig-Maximilians-Universität München"],
    "tu berlin": ["Technical University of Berlin"],
    "tu dresden": ["TUD Dresden University of Technology"],
    "tu delft": ["Delft University of Technology"],
    "tu eindhoven": ["Eindhoven University of Technology"],
    "tu wien": ["TU Wien"],
    "tu vienna": ["TU Wien"],
    "rwth": ["RWTH Aachen University"],
    "rwth aachen": ["RWTH Aachen University"],
    "kit": ["Karlsruhe Institute of Technology"],
    "kth": ["KTH Royal Institute of Technology"],
    "dtu": ["Technical University of Denmark"],
    "ku leuven": ["KU Leuven"],
    "sorbonne": ["Sorbonne Université"],
    "inria": ["Inria"],
}


def expand_institution_queries(institution_query: str) -> list[str]:
    q = institution_query.strip()
    if not q:
        return []
    low = q.lower()
    variants: list[str] = []
    if low in INSTITUTION_ALIAS_MAP:
        variants.extend(INSTITUTION_ALIAS_MAP[low])
    m_tu = re.match(r"^tu\s+([a-zA-Z\-]+)$", low)
    if m_tu:
        city = m_tu.group(1).title()
        variants.extend([f"Technical University of {city}", f"Technical University {city}"])
    m_uc = re.match(r"^uc\s+([a-zA-Z\s]+)$", low)
    if m_uc:
        variants.append(f"University of California, {m_uc.group(1).strip().title()}")
    variants.append(q)
    out: list[str] = []
    for v in variants:
        if v not in out:
            out.append(v)
    return out


@dataclass
class OpenAlexCandidate:
    name: str
    institution: str
    country: str
    country_code: str
    research_area: str
    orcid: str = ""
    raw_affiliations: list[str] = field(default_factory=list)
    inline_email: str = ""
    role_hint: str = ""
    role_category_hint: str = ""
    work_url: str = ""
    oa_pdf_url: str = ""
    arxiv_id: str = ""
    openalex_author_id: str = ""


async def resolve_institutions(
    client: httpx.AsyncClient,
    institution_query: str,
    country_codes: list[str],
) -> list[dict]:
    if not institution_query.strip():
        return []
    cc_filter = "|".join(country_codes)
    queries = expand_institution_queries(institution_query)
    words = [w for w in re.findall(r"[A-Za-z]{4,}", institution_query) if w.lower() not in ("university", "institute", "college")]
    if words:
        queries.append(words[-1])

    seen_ids: set[str] = set()
    collected: list[dict] = []

    for idx, q in enumerate(queries):
        params = {
            "search": q,
            "filter": f"country_code:{cc_filter}",
            "per-page": 5,
        }
        try:
            resp = await client.get(
                "https://api.openalex.org/institutions",
                params=params,
                headers=OPENALEX_HEADERS,
                timeout=12.0,
            )
            if resp.status_code != 200:
                continue
            items = resp.json().get("results", [])
            for item in items:
                cc = (item.get("country_code") or "").upper()
                if not is_us_or_eu_country(cc):
                    continue
                iid = item.get("id", "").rsplit("/", 1)[-1]
                if not iid or iid in seen_ids:
                    continue
                seen_ids.add(iid)
                collected.append(
                    {
                        "id": iid,
                        "name": item.get("display_name", ""),
                        "country_code": cc,
                        "country": country_name_from_code(cc),
                        "homepage_url": item.get("homepage_url") or "",
                    }
                )
            if collected and idx < len(queries) - 1:
                break
        except Exception:
            continue
    return collected[:5]


def _extract_arxiv_id(work: dict) -> str:
    ids = work.get("ids") or {}
    for val in [ids.get("arxiv"), ids.get("doi"), work.get("doi"), work.get("id")]:
        if isinstance(val, str) and ("arxiv.org" in val.lower() or "10.48550/arxiv." in val.lower()):
            m = re.search(r"(\d{4}\.\d{4,5}(?:v\d+)?)", val)
            if m:
                return m.group(1)
    for loc in [work.get("primary_location") or {}, *(work.get("locations") or [])]:
        for key in ("landing_page_url", "pdf_url"):
            u = loc.get(key) or ""
            if "arxiv.org" in u.lower():
                m = re.search(r"(\d{4}\.\d{4,5}(?:v\d+)?)", u)
                if m:
                    return m.group(1)
    return ""


async def search_openalex_candidates(
    client: httpx.AsyncClient,
    research_field: str,
    country_codes: list[str],
    institution_ids: list[str] | None = None,
    institution_query: str = "",
    resolved_inst_names: list[str] | None = None,
    per_page: int = 20,
) -> list[OpenAlexCandidate]:
    base_filters = ["publication_year:2022-2026"]
    if institution_ids:
        base_filters.append(f"authorships.institutions.id:{'|'.join(institution_ids[:5])}")
    elif country_codes:
        base_filters.append(f"authorships.institutions.country_code:{'|'.join(country_codes[:28])}")

    search_terms = " ".join(
        p for p in [research_field.strip(), institution_query.strip() if not institution_ids else ""] if p
    )

    filter_sets = [
        [*base_filters, "primary_location.source.id:S4306400194"],
        [*base_filters, "open_access.is_oa:true"],
        base_filters,
    ]

    works: list[dict] = []
    seen_work_ids: set[str] = set()
    for fset in filter_sets:
        params: dict[str, str | int] = {
            "filter": ",".join(fset),
            "per-page": min(max(per_page, 5), 35),
            "sort": "relevance_score:desc" if search_terms else "publication_date:desc",
        }
        if search_terms:
            params["search"] = search_terms
        try:
            resp = await client.get(
                "https://api.openalex.org/works",
                params=params,
                headers=OPENALEX_HEADERS,
                timeout=15.0,
            )
            if resp.status_code != 200:
                continue
            for w in resp.json().get("results", []):
                wid = w.get("id") or ""
                if wid and wid not in seen_work_ids:
                    seen_work_ids.add(wid)
                    works.append(w)
        except Exception:
            continue

    allowed_set = set(country_codes)
    inst_names_low = [n.lower() for n in (resolved_inst_names or []) if n]
    candidates: list[OpenAlexCandidate] = []
    seen: set[tuple[str, str]] = set()

    for work in works:
        topic = (work.get("primary_topic") or {}).get("display_name") or ""
        if not topic and work.get("topics"):
            topic = (work["topics"][0] or {}).get("display_name") or ""
        research_area = topic or research_field

        primary_loc = work.get("primary_location") or {}
        oa_obj = work.get("open_access") or {}
        work_url = (
            primary_loc.get("landing_page_url")
            or oa_obj.get("oa_url")
            or work.get("doi")
            or work.get("id")
            or ""
        )
        oa_pdf_url = (
            primary_loc.get("pdf_url")
            or oa_obj.get("oa_url")
            or ""
        )
        arxiv_id = _extract_arxiv_id(work)
        authorships = work.get("authorships") or []

        for auth in authorships:
            author_obj = auth.get("author") or {}
            name = (author_obj.get("display_name") or "").strip()
            if not name or " " not in name:
                continue

            insts = auth.get("institutions") or []
            matched_inst = None
            for inst in insts:
                if (inst.get("type") or "").lower() == "company":
                    continue
                cc = (inst.get("country_code") or "").upper()
                if cc in allowed_set and is_us_or_eu_country(cc):
                    if institution_ids:
                        iid = (inst.get("id") or "").rsplit("/", 1)[-1]
                        if iid in institution_ids:
                            matched_inst = inst
                            break
                    elif institution_query:
                        dn_low = (inst.get("display_name") or "").lower()
                        if institution_query.lower() in dn_low or any(n in dn_low for n in inst_names_low):
                            matched_inst = inst
                            break
                        if matched_inst is None:
                            matched_inst = inst
                    else:
                        matched_inst = inst
                        break

            if not matched_inst:
                continue
            if institution_query and not institution_ids:
                inst_name_low = (matched_inst.get("display_name") or "").lower()
                raw_joined = " ".join(auth.get("raw_affiliation_strings") or []).lower()
                if (
                    institution_query.lower() not in inst_name_low
                    and institution_query.lower() not in raw_joined
                    and not any(n in inst_name_low for n in inst_names_low)
                ):
                    continue

            inst_name = (matched_inst.get("display_name") or "").strip()
            cc = (matched_inst.get("country_code") or "").upper()
            key = (name.lower(), cc)
            if key in seen:
                continue
            seen.add(key)

            raw_affs = auth.get("raw_affiliation_strings") or []
            aff_text = " ".join(raw_affs)
            emails_in_aff = extract_academic_emails(aff_text)
            inline_email = match_email_to_author(name, emails_in_aff, total_authors=len(authorships)) if emails_in_aff else ""
            cat, lbl = classify_role(aff_text)

            candidates.append(
                OpenAlexCandidate(
                    name=name,
                    institution=inst_name,
                    country=country_name_from_code(cc),
                    country_code=cc,
                    research_area=research_area,
                    orcid=(author_obj.get("orcid") or "").strip(),
                    raw_affiliations=raw_affs,
                    inline_email=inline_email,
                    role_hint=lbl,
                    role_category_hint=cat,
                    work_url=work_url,
                    oa_pdf_url=oa_pdf_url,
                    arxiv_id=arxiv_id,
                    openalex_author_id=(author_obj.get("id") or "").strip(),
                )
            )

    return candidates
