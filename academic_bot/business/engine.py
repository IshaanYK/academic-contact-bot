from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable
from urllib.parse import urlparse
import httpx

from academic_bot.business.models import BusinessContact, BusinessSearchRequest
from academic_bot.business.sources.company_crawler import crawl_company_website
from academic_bot.business.sources.github_orgs import search_github_business_leads
from academic_bot.business.sources.gleif import search_gleif_companies
from academic_bot.business.sources.hn_yc import search_hn_startups
from academic_bot.business.sources.openalex_companies import search_openalex_company_leads
from academic_bot.business.sources.optional_paid import search_optional_paid_sources
from academic_bot.business.sources.sec_edgar import search_sec_edgar_companies
from academic_bot.business.sources.yc_directory import search_yc_companies_and_founders
from academic_bot.extractors import extract_academic_emails, match_email_to_author
from academic_bot.geo import normalize_country_filter
from academic_bot.sources.web_discovery import fetch_html
from academic_bot.telemetry import emit_pipeline_event
from academic_bot.verifier import verify_email

ProgressCallback = Callable[[str], Awaitable[None] | None]


async def _emit(cb: ProgressCallback | None, msg: str) -> None:
    if not cb:
        return
    res = cb(msg)
    if asyncio.iscoroutine(res):
        await res


def compute_confidence(contact: BusinessContact) -> tuple[str, float]:
    score = 0.2
    if contact.business_email:
        score += 0.3
        if contact.email_mx_valid:
            score += 0.25
    if contact.designation:
        score += 0.1
    if contact.company_website:
        score += 0.08
    if contact.profile_url:
        score += 0.07
    score = min(round(score, 2), 0.99)
    if score >= 0.75:
        return "High", score
    if score >= 0.45:
        return "Medium", score
    return "Low", score


def _merge_business_contact(existing: BusinessContact, incoming: BusinessContact) -> BusinessContact:
    if not existing.business_email and incoming.business_email:
        existing.business_email = incoming.business_email
        existing.email_mx_valid = incoming.email_mx_valid
        existing.email_status = incoming.email_status
        existing.email_detail = incoming.email_detail
        existing.source_url = incoming.source_url
        existing.source_type = incoming.source_type
    if not existing.designation and incoming.designation:
        existing.designation = incoming.designation
    if not existing.profile_url and incoming.profile_url:
        existing.profile_url = incoming.profile_url
    if not existing.company_website and incoming.company_website:
        existing.company_website = incoming.company_website
    if not existing.location and incoming.location:
        existing.location = incoming.location
    if not existing.business_category and incoming.business_category:
        existing.business_category = incoming.business_category
    if len(incoming.company_name) > len(existing.company_name) and not existing.company_name:
        existing.company_name = incoming.company_name
    return existing


def deduplicate_business_contacts(contacts: list[BusinessContact]) -> list[BusinessContact]:
    # Merge any email extracted for the same company website onto founders missing email
    domain_emails: dict[str, list[str]] = {}
    for c in contacts:
        host = (urlparse(c.company_website).hostname or "").replace("www.", "").lower()
        if host and c.business_email:
            domain_emails.setdefault(host, []).append(c.business_email)

    merged: dict[tuple[str, str], BusinessContact] = {}
    for c in contacts:
        host = (urlparse(c.company_website).hostname or "").replace("www.", "").lower()
        if not c.business_email and host in domain_emails:
            matched = match_email_to_author(c.full_name, domain_emails[host], total_authors=2)
            if matched:
                c.business_email = matched
        comp_key = host or c.company_name.strip().lower()[:18]
        key = (c.full_name.strip().lower(), comp_key)
        if key in merged:
            merged[key] = _merge_business_contact(merged[key], c)
        else:
            merged[key] = c
    return list(merged.values())


def _country_code_from_input(country: str) -> str:
    if not country.strip():
        return ""
    low = country.strip().lower()
    if low in ("united states", "usa", "us"):
        return "US"
    if low in ("united kingdom", "uk", "great britain"):
        return "GB"
    if low == "canada":
        return "CA"
    if low == "india":
        return "IN"
    codes = normalize_country_filter(country)
    return codes[0] if len(codes) == 1 else ""


async def _track_biz_source(source_id: str, label: str, coro, timeout_s: float = 16.0):
    t0 = time.perf_counter()
    await emit_pipeline_event({"type": "source", "id": source_id, "label": label, "status": "running", "count": 0})
    try:
        res = await asyncio.wait_for(coro, timeout=timeout_s)
        if isinstance(res, tuple) and len(res) == 2:
            cnt = len(res[0] or []) + len(res[1] or [])
        elif isinstance(res, list):
            cnt = len(res)
        else:
            cnt = 0
        ms = int((time.perf_counter() - t0) * 1000)
        await emit_pipeline_event({"type": "source", "id": source_id, "label": label, "status": "done", "count": cnt, "elapsed_ms": ms})
        return res
    except Exception:
        ms = int((time.perf_counter() - t0) * 1000)
        await emit_pipeline_event({"type": "source", "id": source_id, "label": label, "status": "done", "count": 0, "elapsed_ms": ms})
        return []


async def run_business_search(
    req: BusinessSearchRequest,
    progress_cb: ProgressCallback | None = None,
) -> list[BusinessContact]:
    query_terms = " ".join(p for p in (req.subcategory, req.keywords, req.industry) if p and p.strip()).strip()
    location_parts = [p.strip() for p in (req.city, req.state, req.country) if p and p.strip()]
    location_hint = ", ".join(location_parts)
    cc = _country_code_from_input(req.country)
    category = req.industry.strip() or "Business"

    if not query_terms and not req.company_name.strip() and not req.job_title.strip():
        return []

    limits = httpx.Limits(max_connections=40, max_keepalive_connections=20)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        t_plan = time.perf_counter()
        await emit_pipeline_event({
            "type": "agent_plan",
            "mode": "business",
            "parsed": {
                "industry": category,
                "subcategory": req.subcategory,
                "job_title": req.job_title,
                "location": location_hint or "Global",
                "company_name": req.company_name,
                "limit": req.limit,
            },
            "elapsed_ms": 0,
        })
        await emit_pipeline_event({"type": "stage", "id": "plan", "status": "done", "detail": f"Targeted {category} ({req.job_title or 'Decision-makers'}) · {location_hint or 'Global'}", "elapsed_ms": int((time.perf_counter() - t_plan) * 1000)})

        t_fan = time.perf_counter()
        await emit_pipeline_event({"type": "stage", "id": "fanout", "status": "running", "detail": "Querying YC directory, HN startups, GitHub Orgs, OpenAlex Corp, GLEIF & SEC EDGAR"})
        await _emit(progress_cb, "Querying YC directory, startup feeds, GitHub orgs, company registries, and OpenAlex corporate records...")

        yc_task = _track_biz_source("yc_directory", "YC Directory", search_yc_companies_and_founders(
            client=client,
            industry=req.industry,
            subcategory=req.subcategory,
            keywords=req.keywords,
            country=req.country,
            state=req.state,
            city=req.city,
            company_name=req.company_name,
            company_size=req.company_size,
            max_companies=min(max(req.limit, 20), 40),
        ))
        hn_task = _track_biz_source("hn_yc", "HN Startups", search_hn_startups(
            client=client,
            query_terms=req.company_name or query_terms,
            business_category=category,
            location_hint=location_hint,
            hits_per_page=25,
        ))
        gh_task = _track_biz_source("github_orgs", "GitHub Orgs", search_github_business_leads(
            client=client,
            query_terms=query_terms,
            business_category=category,
            location_hint=location_hint,
            company_query=req.company_name,
        ))
        oa_task = _track_biz_source("openalex_companies", "OpenAlex Corp", search_openalex_company_leads(
            client=client,
            query_terms=req.subcategory or req.keywords or req.industry,
            country_code=cc,
            company_name=req.company_name,
            business_category=category,
            location_hint=location_hint,
        ))
        gleif_task = _track_biz_source("gleif", "GLEIF Registry", search_gleif_companies(
            client=client,
            company_query=req.company_name or (req.subcategory or req.keywords or "").split()[0] if (req.company_name or req.subcategory or req.keywords) else "",
            country_code=cc,
            page_size=6,
        ))
        sec_task = _track_biz_source("sec_edgar", "SEC EDGAR", search_sec_edgar_companies(
            client=client,
            company_query=req.company_name,
            limit=5,
        ) if (req.company_name.strip() and cc in ("", "US")) else asyncio.sleep(0, result=[]))
        paid_task = _track_biz_source("optional_paid", "Optional APIs", search_optional_paid_sources(
            client=client,
            query_terms=query_terms,
            company_name=req.company_name,
            business_category=category,
            location_hint=location_hint,
            job_title=req.job_title,
        ))

        gathered = await asyncio.gather(
            yc_task, hn_task, gh_task, oa_task, gleif_task, sec_task, paid_task,
            return_exceptions=True,
        )
        await emit_pipeline_event({"type": "stage", "id": "fanout", "status": "done", "detail": "Company directories & public registries completed", "elapsed_ms": int((time.perf_counter() - t_fan) * 1000)})

        all_contacts: list[BusinessContact] = []
        company_targets: list[dict] = []

        # Direct domain target if user typed a domain like stripe.com
        if req.company_name.strip() and "." in req.company_name and " " not in req.company_name.strip():
            dom = req.company_name.strip().lower()
            url = dom if dom.startswith("http") else f"https://{dom}"
            company_targets.append(
                {
                    "company_name": dom.split(".")[0].title(),
                    "website": url,
                    "category": category,
                    "location": location_hint,
                }
            )

        for res in gathered:
            if isinstance(res, tuple) and len(res) == 2:
                all_contacts.extend(res[0] or [])
                company_targets.extend(res[1] or [])
            elif isinstance(res, list):
                company_targets.extend(res)

        # Deduplicate company websites to crawl
        seen_hosts: set[str] = set()
        crawl_queue: list[dict] = []
        for comp in company_targets:
            site = (comp.get("website") or "").strip()
            if not site.startswith("http"):
                continue
            host = (urlparse(site).hostname or "").replace("www.", "").lower()
            if not host or host in seen_hosts:
                continue
            seen_hosts.add(host)
            crawl_queue.append(comp)
            if len(crawl_queue) >= 22:
                break

        # Also extract emails directly from crawled company pages to match against YC/GitHub founders
        company_page_emails: dict[str, tuple[list[str], str]] = {}
        t_crawl = time.perf_counter()
        await emit_pipeline_event({"type": "stage", "id": "crawl", "status": "running", "detail": f"Scanning {len(crawl_queue)} company websites for team & leadership contacts"})
        if crawl_queue:
            await _emit(progress_cb, f"Crawling public team & contact pages on {len(crawl_queue)} company websites...")
            crawl_sem = asyncio.Semaphore(8)

            async def _crawl_one(comp: dict) -> list[BusinessContact]:
                async with crawl_sem:
                    site = comp["website"]
                    host = (urlparse(site).hostname or "").replace("www.", "").lower()
                    res_list = await crawl_company_website(
                        client=client,
                        website_url=site,
                        company_name=comp.get("company_name") or "",
                        business_category=comp.get("category") or category,
                        location=comp.get("location") or location_hint,
                    )
                    # Also check homepage + /about + /contact directly for founder-matchable emails
                    for suffix in ("", "/about", "/contact", "/team"):
                        page_u = site.rstrip("/") + suffix
                        html = await fetch_html(client, page_u)
                        if html:
                            ems = extract_academic_emails(html[:120_000])
                            if ems:
                                prev_ems, _ = company_page_emails.get(host, ([], page_u))
                                for e in ems:
                                    if e not in prev_ems:
                                        prev_ems.append(e)
                                company_page_emails[host] = (prev_ems, page_u)
                                break
                    return res_list

            crawl_tasks = [asyncio.create_task(_crawl_one(c)) for c in crawl_queue]
            done_c, pend_c = await asyncio.wait(crawl_tasks, timeout=22.0)
            for p in pend_c:
                p.cancel()
            for dt in done_c:
                try:
                    res_c = dt.result()
                    if isinstance(res_c, list):
                        all_contacts.extend(res_c)
                except Exception:
                    pass

        for c in all_contacts:
            if not c.business_email and c.company_website:
                host = (urlparse(c.company_website).hostname or "").replace("www.", "").lower()
                if host in company_page_emails:
                    ems, src_u = company_page_emails[host]
                    matched = match_email_to_author(c.full_name, ems, total_authors=2)
                    if matched:
                        c.business_email = matched
                        c.source_url = src_u

        # Deduplicate & filter
        deduped = deduplicate_business_contacts(all_contacts)
        filtered: list[BusinessContact] = []
        title_tokens = [t.strip().lower() for t in req.job_title.split(",") if t.strip()]

        for c in deduped:
            if req.company_name.strip():
                cq = req.company_name.strip().lower()
                if cq not in c.company_name.lower() and cq not in c.company_website.lower() and cq not in c.business_email.lower():
                    continue
            if title_tokens:
                des_low = c.designation.lower()
                if not any(tok in des_low for tok in title_tokens):
                    # Keep founders/CEOs when searching leadership broadly, otherwise skip mismatch
                    if not (any(k in title_tokens for k in ("founder", "ceo")) and any(k in des_low for k in ("founder", "ceo", "president", "managing"))):
                        continue
            if req.only_with_email and not c.business_email:
                continue
            filtered.append(c)

        await emit_pipeline_event({"type": "stage", "id": "crawl", "status": "done", "detail": f"Crawled {len(crawl_queue)} company sites · {len(filtered)} matched contacts", "elapsed_ms": int((time.perf_counter() - t_crawl) * 1000)})

        # Verify MX for all extracted business emails
        emails_to_check = [c for c in filtered if c.business_email]
        await emit_pipeline_event({"type": "stage", "id": "verify", "status": "running", "detail": f"Verifying live DNS MX records for {len(emails_to_check)} emails"})
        if emails_to_check:
            await _emit(progress_cb, f"Verifying MX records for {len(emails_to_check)} business emails...")
            mx_cache: dict[str, tuple[bool, list[str]]] = {}
            ver_sem = asyncio.Semaphore(16)

            async def _verify_biz(contact: BusinessContact) -> None:
                async with ver_sem:
                    vres = await verify_email(
                        contact.business_email,
                        client=client,
                        mx_cache=mx_cache,
                        check_smtp=False,
                        check_public=False,
                        known_source_url=contact.source_url,
                    )
                    if not vres.mx_valid:
                        contact.business_email = ""
                        contact.email_status = ""
                        contact.email_mx_valid = None
                        contact.email_detail = ""
                    else:
                        contact.email_status = vres.status
                        contact.email_mx_valid = vres.mx_valid
                        contact.email_detail = vres.detail

            await asyncio.gather(*[_verify_biz(c) for c in emails_to_check], return_exceptions=True)
            if req.only_with_email:
                filtered = [c for c in filtered if c.business_email]

        for c in filtered:
            conf_lbl, conf_score = compute_confidence(c)
            c.confidence = conf_lbl
            c.confidence_score = conf_score

        filtered.sort(
            key=lambda c: (
                0 if (c.business_email and c.email_mx_valid) else (1 if c.business_email else 2),
                -c.confidence_score,
                c.full_name.lower(),
            )
        )
        final = filtered[: req.limit]
        em_cnt = sum(1 for c in final if c.business_email)
        await emit_pipeline_event({"type": "stage", "id": "verify", "status": "done", "detail": f"Verified {em_cnt} business emails with live MX & confidence scoring", "elapsed_ms": int((time.perf_counter() - t_crawl) * 1000)})
        await _emit(progress_cb, f"Done: {len(final)} business contacts found ({em_cnt} with verified business emails).")
        return final
