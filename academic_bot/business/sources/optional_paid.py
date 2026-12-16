from __future__ import annotations

from urllib.parse import urlparse
import httpx

from academic_bot.business.models import BusinessContact
from academic_bot.config import get_settings
from academic_bot.extractors import is_valid_academic_email


def active_optional_providers() -> list[str]:
    s = get_settings()
    active = []
    if s.serper_api_key.strip():
        active.append("serper")
    if s.tavily_api_key.strip():
        active.append("tavily")
    if s.hunter_api_key.strip():
        active.append("hunter")
    if s.apollo_api_key.strip():
        active.append("apollo")
    return active


async def search_optional_paid_sources(
    client: httpx.AsyncClient,
    query_terms: str,
    company_name: str = "",
    business_category: str = "",
    location_hint: str = "",
    job_title: str = "",
) -> tuple[list[BusinessContact], list[dict]]:
    """Run optional configured paid APIs (Serper, Tavily, Hunter, Apollo); completely skipped when keys are unset."""
    s = get_settings()
    contacts: list[BusinessContact] = []
    companies: list[dict] = []

    # 1. Serper.dev (Google Search JSON) -> discovers company team/leadership URLs
    if s.serper_api_key.strip():
        q = " ".join(p for p in (company_name or query_terms, job_title, location_hint, "team OR leadership OR about") if p).strip()
        try:
            r = await client.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": s.serper_api_key.strip(), "Content-Type": "application/json"},
                json={"q": q, "num": 10},
                timeout=8.0,
            )
            if r.status_code == 200:
                for item in r.json().get("organic", []):
                    link = item.get("link") or ""
                    host = (urlparse(link).hostname or "").replace("www.", "")
                    if link and host:
                        companies.append(
                            {
                                "company_name": host.split(".")[0].title(),
                                "website": f"https://{urlparse(link).hostname}",
                                "category": business_category,
                                "location": location_hint,
                            }
                        )
        except Exception:
            pass

    # 2. Tavily Search API
    if s.tavily_api_key.strip():
        q = " ".join(p for p in (company_name or query_terms, job_title, location_hint, "founders leadership") if p).strip()
        try:
            r = await client.post(
                "https://api.tavily.com/search",
                json={"api_key": s.tavily_api_key.strip(), "query": q, "max_results": 8},
                timeout=8.0,
            )
            if r.status_code == 200:
                for item in r.json().get("results", []):
                    link = item.get("url") or ""
                    host = (urlparse(link).hostname or "").replace("www.", "")
                    if link and host:
                        companies.append(
                            {
                                "company_name": host.split(".")[0].title(),
                                "website": f"https://{urlparse(link).hostname}",
                                "category": business_category,
                                "location": location_hint,
                            }
                        )
        except Exception:
            pass

    # 3. Hunter.io Domain Search (when company domain or name is provided)
    if s.hunter_api_key.strip() and company_name.strip():
        params = {"api_key": s.hunter_api_key.strip(), "limit": 20}
        if "." in company_name:
            params["domain"] = company_name.strip()
        else:
            params["company"] = company_name.strip()
        try:
            r = await client.get("https://api.hunter.io/v2/domain-search", params=params, timeout=8.0)
            if r.status_code == 200:
                data = r.json().get("data") or {}
                dom = data.get("domain") or ""
                org = data.get("organization") or company_name
                for em in data.get("emails") or []:
                    addr = (em.get("value") or "").strip().lower()
                    fname = f"{em.get('first_name') or ''} {em.get('last_name') or ''}".strip()
                    if not fname or not addr or not is_valid_academic_email(addr):
                        continue
                    sources = em.get("sources") or []
                    src_u = sources[0].get("uri") if sources else (f"https://{dom}" if dom else "")
                    contacts.append(
                        BusinessContact(
                            full_name=fname,
                            designation=em.get("position") or "",
                            company_name=org,
                            business_category=business_category,
                            business_email=addr,
                            profile_url=em.get("linkedin") or "",
                            company_website=f"https://{dom}" if dom else "",
                            location=location_hint,
                            source_url=src_u,
                            source_type="hunter",
                        )
                    )
        except Exception:
            pass

    # 4. Apollo.io People Search (optional)
    if s.apollo_api_key.strip():
        payload: dict = {"page": 1, "per_page": 20}
        if job_title.strip():
            payload["person_titles"] = [t.strip() for t in job_title.split(",") if t.strip()]
        if location_hint.strip():
            payload["person_locations"] = [location_hint.strip()]
        if query_terms.strip():
            payload["q_keywords"] = query_terms.strip()
        try:
            r = await client.post(
                "https://api.apollo.io/v1/mixed_people/search",
                headers={"X-Api-Key": s.apollo_api_key.strip(), "Content-Type": "application/json"},
                json=payload,
                timeout=10.0,
            )
            if r.status_code == 200:
                for p in r.json().get("people") or []:
                    name = (p.get("name") or "").strip()
                    if not name:
                        continue
                    org = p.get("organization") or {}
                    email = (p.get("email") or "").strip().lower()
                    if email and not is_valid_academic_email(email):
                        email = ""
                    loc = ", ".join(x for x in (p.get("city"), p.get("state"), p.get("country")) if x)
                    contacts.append(
                        BusinessContact(
                            full_name=name,
                            designation=p.get("title") or "",
                            company_name=org.get("name") or "",
                            business_category=business_category,
                            business_email=email,
                            profile_url=p.get("linkedin_url") or "",
                            company_website=org.get("website_url") or "",
                            location=loc or location_hint,
                            source_url=p.get("linkedin_url") or org.get("website_url") or "https://app.apollo.io",
                            source_type="apollo",
                        )
                    )
        except Exception:
            pass

    return contacts, companies
