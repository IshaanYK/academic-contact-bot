from __future__ import annotations

import httpx

from academic_bot.config import get_settings


async def search_sec_edgar_companies(
    client: httpx.AsyncClient,
    company_query: str,
    limit: int = 6,
) -> list[dict]:
    """Query official SEC EDGAR company tickers & submission metadata for US public companies."""
    q = company_query.strip().lower()
    if not q:
        return []
    ua = get_settings().sec_user_agent or "ScholarScout/0.3 (contact@localhost)"
    headers = {"User-Agent": ua, "Accept": "application/json"}

    try:
        resp = await client.get("https://www.sec.gov/files/company_tickers.json", headers=headers, timeout=8.0)
        if resp.status_code != 200:
            return []
        tickers = resp.json()
    except Exception:
        return []

    matches: list[tuple[str, str]] = []
    for entry in tickers.values():
        title = (entry.get("title") or "").strip()
        ticker = (entry.get("ticker") or "").strip()
        if q in title.lower() or q == ticker.lower():
            cik = str(entry.get("cik_str") or "").zfill(10)
            matches.append((cik, title))
        if len(matches) >= limit:
            break

    out: list[dict] = []
    for cik, title in matches[:4]:
        try:
            r2 = await client.get(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=headers, timeout=7.0)
            if r2.status_code != 200:
                continue
            d = r2.json()
            sic_desc = (d.get("sicDescription") or "").strip()
            website = (d.get("website") or "").strip()
            if website and not website.startswith("http"):
                website = "https://" + website
            addrs = (d.get("addresses") or {}).get("business") or {}
            city = (addrs.get("city") or "").strip()
            state = (addrs.get("stateOrCountry") or "").strip()
            loc = ", ".join(p for p in (city, state, "United States") if p)
            out.append(
                {
                    "company_name": d.get("name") or title,
                    "website": website,
                    "category": sic_desc,
                    "location": loc,
                    "registry_url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                }
            )
        except Exception:
            continue
    return out
