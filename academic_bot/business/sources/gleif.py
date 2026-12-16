from __future__ import annotations

import httpx


async def search_gleif_companies(
    client: httpx.AsyncClient,
    company_query: str,
    country_code: str = "",
    page_size: int = 8,
) -> list[dict]:
    """Query the official GLEIF Legal Entity Identifier (LEI) registry for verified companies & locations."""
    if not company_query.strip():
        return []
    params: dict[str, str | int] = {
        "filter[entity.legalName]": company_query.strip(),
        "page[size]": page_size,
    }
    if country_code and len(country_code) == 2:
        params["filter[entity.legalAddress.country]"] = country_code.upper()

    try:
        resp = await client.get("https://api.gleif.org/api/v1/lei-records", params=params, timeout=8.0)
        if resp.status_code != 200:
            return []
        data = resp.json().get("data") or []
    except Exception:
        return []

    companies: list[dict] = []
    for item in data:
        attrs = item.get("attributes") or {}
        ent = attrs.get("entity") or {}
        name = ((ent.get("legalName") or {}).get("name") or "").strip()
        addr = ent.get("legalAddress") or {}
        city = (addr.get("city") or "").strip()
        region = (addr.get("region") or "").strip()
        cc = (addr.get("country") or "").strip()
        loc = ", ".join(p for p in (city, region, cc) if p)
        if name:
            companies.append(
                {
                    "company_name": name,
                    "website": "",
                    "category": "",
                    "location": loc,
                    "registry_url": f"https://search.gleif.org/#/record/{item.get('id', '')}",
                }
            )
    return companies
