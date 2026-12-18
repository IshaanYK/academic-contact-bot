from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable
import httpx
import pymupdf

from academic_bot.extractors import classify_role, extract_academic_emails, match_email_to_author, parse_academic_page
from academic_bot.geo import email_matches_target_country, infer_country_from_host, normalize_country_filter, url_matches_us_or_eu
from academic_bot.models import ALL_ROLES, ResearcherContact, SearchRequest
from academic_bot.telemetry import emit_pipeline_event
from academic_bot.sources.arxiv import search_arxiv_contacts
from academic_bot.sources.europepmc import search_europepmc
from academic_bot.sources.github_academic import search_github_academic_contacts
from academic_bot.sources.hal import search_hal_contacts
from academic_bot.sources.openalex import (
    OpenAlexCandidate,
    expand_institution_queries,
    resolve_institutions,
    search_openalex_candidates,
)
from academic_bot.sources.openreview import search_openreview_contacts
from academic_bot.sources.orcid import fetch_orcid_profile, search_orcid_contacts
from academic_bot.sources.pubmed import search_pubmed_contacts
from academic_bot.verifier import verify_email
from academic_bot.sources.web_discovery import (
    BROWSER_HEADERS,
    build_academic_search_queries,
    ddg_html_search,
    enrich_person_from_web,
    extract_arxiv_emails_for_author,
    fetch_arxiv_paper_emails,
    fetch_html,
    probe_institution_people_pages,
)

ProgressCallback = Callable[[str], Awaitable[None] | None]


async def _emit(cb: ProgressCallback | None, msg: str) -> None:
    if not cb:
        return
    res = cb(msg)
    if asyncio.iscoroutine(res):
        await res


def _merge_contact(existing: ResearcherContact, incoming: ResearcherContact) -> ResearcherContact:
    # Prefer entry with an email, then university_page over paper/openalex
    if not existing.email and incoming.email:
        existing.email = incoming.email
        existing.source_url = incoming.source_url
        existing.source_type = incoming.source_type
    elif existing.source_type != "university_page" and incoming.source_type == "university_page" and incoming.email:
        existing.source_url = incoming.source_url
        existing.source_type = incoming.source_type
    if existing.current_role in ("Academic Researcher / Author", "Academic Author") and incoming.current_role not in ("Academic Researcher / Author", "Academic Author"):
        existing.current_role = incoming.current_role
        existing.role_category = incoming.role_category
    if not existing.research_area and incoming.research_area:
        existing.research_area = incoming.research_area
    if not existing.country and incoming.country:
        existing.country = incoming.country
    return existing


def _parse_pdf_bytes(raw: bytes) -> tuple[list[str], str, str]:
    doc = pymupdf.open(stream=raw, filetype="pdf")
    text = doc[0].get_text("text")[:12_000] if len(doc) > 0 else ""
    doc.close()
    return extract_academic_emails(text), *classify_role(text[:4000])


async def _fetch_oa_url_emails(
    client: httpx.AsyncClient,
    url: str,
    cache: dict[str, tuple[list[str], str, str]],
    lock: asyncio.Lock,
) -> tuple[list[str], str, str]:
    """Fetch an open-access PDF or HTML page once and return (emails, role_cat, role_lbl)."""
    if not url or "arxiv.org" in url.lower():
        return [], "", ""
    async with lock:
        if url in cache:
            return cache[url]
    emails: list[str] = []
    role_cat, role_lbl = "", ""
    try:
        resp = await client.get(url, headers=BROWSER_HEADERS, timeout=6.0, follow_redirects=True)
        if resp.status_code == 200 and len(resp.content) <= 4_000_000:
            ctype = (resp.headers.get("content-type") or "").lower()
            if "pdf" in ctype or resp.content[:4] == b"%PDF":
                emails, role_cat, role_lbl = await asyncio.to_thread(_parse_pdf_bytes, resp.content)
            elif "html" in ctype or "text" in ctype:
                snippet = resp.text[:90_000]
                emails = extract_academic_emails(snippet)
                role_cat, role_lbl = classify_role(snippet[:10_000])
    except Exception:
        pass
    async with lock:
        cache[url] = (emails, role_cat, role_lbl)
    return emails, role_cat, role_lbl


async def _enrich_openalex_candidate(
    client: httpx.AsyncClient,
    cand: OpenAlexCandidate,
    country_codes: list[str],
    sem: asyncio.Semaphore,
    oa_cache: dict[str, tuple[list[str], str, str]],
    oa_lock: asyncio.Lock,
    arxiv_cache: dict[str, tuple[list[str], str]],
    arxiv_lock: asyncio.Lock,
    allow_web_lookup: bool = True,
) -> ResearcherContact | None:
    async with sem:
        email = cand.inline_email
        role_cat = cand.role_category_hint
        role_lbl = cand.role_hint
        source_url = cand.work_url or cand.orcid or cand.openalex_author_id
        source_type = "openalex"

        # 1. ORCID public record
        if cand.orcid:
            prof = await fetch_orcid_profile(client, cand.orcid)
            if prof:
                if prof.role_category and not role_cat:
                    role_cat = prof.role_category
                    role_lbl = prof.current_role
                if prof.email and not email:
                    email = prof.email
                    source_url = prof.orcid_url
                    source_type = "orcid"
                if not email and prof.researcher_urls:
                    for rurl in prof.researcher_urls[:2]:
                        html = await fetch_html(client, rurl)
                        if html:
                            found_emails = extract_academic_emails(html)
                            matched = match_email_to_author(cand.name, found_emails, total_authors=2)
                            if not role_cat:
                                rc, rl = classify_role(html[:10_000])
                                if rc:
                                    role_cat, role_lbl = rc, rl
                            if matched:
                                email = matched
                                source_url = rurl
                                source_type = "university_page"
                                break

        # 2. arXiv HTML / PDF pages 1-2 (shared cache across authors)
        if not email and cand.arxiv_id:
            ax_email, ax_url = await extract_arxiv_emails_for_author(
                client, cand.arxiv_id, cand.name, total_authors=2, cache=arxiv_cache, lock=arxiv_lock
            )
            if ax_email:
                email = ax_email
                source_url = ax_url
                source_type = "arxiv"

        # 3. Open-Access PDF / Landing page (OpenReview, ACL, PMLR, bioRxiv, university repos)
        if not email and cand.oa_pdf_url:
            oa_emails, oa_rc, oa_rl = await _fetch_oa_url_emails(client, cand.oa_pdf_url, oa_cache, oa_lock)
            if oa_rc and not role_cat:
                role_cat, role_lbl = oa_rc, oa_rl
            if oa_emails:
                matched = match_email_to_author(cand.name, oa_emails, total_authors=2)
                if matched:
                    email = matched
                    source_url = cand.oa_pdf_url
                    source_type = "oa_paper"

        # 4. Targeted web search for researcher homepage/directory page
        if allow_web_lookup and (not email or not role_cat):
            w_email, w_cat, w_lbl, w_url = await enrich_person_from_web(
                client,
                name=cand.name,
                institution=cand.institution,
                country=cand.country,
                country_codes=country_codes,
                research_area=cand.research_area,
            )
            if w_cat and not role_cat:
                role_cat, role_lbl = w_cat, w_lbl
            if w_email and not email:
                email = w_email
                source_url = w_url
                source_type = "university_page"
            elif w_url and source_type == "openalex":
                source_url = w_url
                source_type = "university_page"

        if not role_cat:
            role_cat = "PhD Graduate in Academia"
            role_lbl = "Academic Researcher / Author"

        if not source_url:
            return None

        return ResearcherContact(
            name=cand.name,
            current_role=role_lbl,
            role_category=role_cat,
            institution=cand.institution,
            country=cand.country,
            research_area=cand.research_area,
            email=email,
            source_url=source_url,
            source_type=source_type,
        )


async def _track_source(source_id: str, label: str, coro, timeout_s: float = 16.0):
    t0 = time.perf_counter()
    await emit_pipeline_event({"type": "source", "id": source_id, "label": label, "status": "running", "count": 0})
    try:
        res = await asyncio.wait_for(coro, timeout=timeout_s)
        cnt = len(res) if isinstance(res, list) else 0
        ms = int((time.perf_counter() - t0) * 1000)
        await emit_pipeline_event({"type": "source", "id": source_id, "label": label, "status": "done", "count": cnt, "elapsed_ms": ms})
        return res
    except Exception:
        ms = int((time.perf_counter() - t0) * 1000)
        await emit_pipeline_event({"type": "source", "id": source_id, "label": label, "status": "done", "count": 0, "elapsed_ms": ms})
        return []


async def run_search(
    req: SearchRequest,
    progress_cb: ProgressCallback | None = None,
) -> list[ResearcherContact]:
    country_codes = normalize_country_filter(req.country)
    selected_roles = set(req.roles or ALL_ROLES)

    if not req.research_field.strip() and not req.institution.strip():
        return []

    limits = httpx.Limits(max_connections=60, max_keepalive_connections=30)
    async with httpx.AsyncClient(limits=limits, follow_redirects=True) as client:
        t_plan = time.perf_counter()
        await emit_pipeline_event({"type": "stage", "id": "plan", "status": "running", "detail": "Resolving institutions & US/EU aliases"})
        await _emit(progress_cb, "Resolving target US/EU institutions and search queries...")
        resolved_insts = await resolve_institutions(client, req.institution, country_codes)
        inst_ids = [i["id"] for i in resolved_insts if i.get("id")]
        inst_names = [i["name"] for i in resolved_insts if i.get("name")]
        inst_homepages = [i["homepage_url"] for i in resolved_insts if i.get("homepage_url")]
        inst_aliases = [req.institution.strip()] if req.institution.strip() else []
        for n in inst_names:
            if n not in inst_aliases:
                inst_aliases.append(n)
        for ex in expand_institution_queries(req.institution):
            if ex not in inst_aliases:
                inst_aliases.append(ex)

        # Launch discovery streams concurrently
        queries = build_academic_search_queries(
            research_field=req.research_field,
            country_codes=country_codes,
            institution_query=req.institution,
            institution_homepages=inst_homepages,
        )
        await emit_pipeline_event({
            "type": "agent_plan",
            "mode": "academic",
            "parsed": {
                "field": req.research_field,
                "country": req.country,
                "institution": req.institution,
                "resolved_institutions": inst_names[:4],
                "roles": sorted(selected_roles),
                "queries": queries[:2],
            },
            "elapsed_ms": int((time.perf_counter() - t_plan) * 1000),
        })
        await emit_pipeline_event({"type": "stage", "id": "plan", "status": "done", "detail": f"Planned {len(queries)} queries · {len(inst_names) or 'All'} institution targets", "elapsed_ms": int((time.perf_counter() - t_plan) * 1000)})

        t_fan = time.perf_counter()
        await emit_pipeline_event({"type": "stage", "id": "fanout", "status": "running", "detail": "Fan-out across OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL & GitHub"})
        await _emit(progress_cb, "Searching OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL, GitHub & university pages...")

        oa_task = _track_source("openalex", "OpenAlex", search_openalex_candidates(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_ids=inst_ids or None,
            institution_query=req.institution,
            resolved_inst_names=inst_names,
            per_page=35,
        ))
        orcid_task = _track_source("orcid", "ORCID", search_orcid_contacts(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_aliases=inst_aliases if req.institution.strip() else None,
            rows=120,
            phd_focus=(selected_roles == {"PhD Student"}),
        ))
        arxiv_task = _track_source("arxiv", "arXiv", search_arxiv_contacts(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_aliases=inst_aliases if req.institution.strip() else None,
            max_papers=45,
        ))
        pubmed_task = _track_source("pubmed", "PubMed", search_pubmed_contacts(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_query=inst_names[0] if inst_names else req.institution,
            retmax=100,
        ))
        epmc_task = _track_source("europepmc", "EuropePMC", search_europepmc(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_query=inst_names[0] if inst_names else req.institution,
            page_size=45,
        ))
        openreview_task = _track_source("openreview", "OpenReview", search_openreview_contacts(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_query=req.institution.strip(),
            limit=16,
        ))
        hal_task = _track_source("hal", "HAL EU", search_hal_contacts(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_query=req.institution.strip() or (inst_names[0] if inst_names else ""),
            rows=25,
        ))
        github_task = _track_source("github", "GitHub", search_github_academic_contacts(
            client=client,
            research_field=req.research_field,
            country_codes=country_codes,
            institution_query=req.institution.strip(),
            per_page=10,
        ))
        # Pace DDG sequentially inside one task to avoid 202 rate limits
        async def _run_ddg_all() -> list[tuple[str, str]]:
            hits: list[tuple[str, str]] = []
            for idx, q in enumerate(queries[:2]):
                if idx > 0:
                    await asyncio.sleep(0.8)
                res = await ddg_html_search(client, q, max_results=6)
                if not res:
                    break
                hits.extend(res)
            return hits

        ddg_task = _track_source("web_search", "Directory Discovery", _run_ddg_all())
        probe_tasks = [
            _track_source(
                "web_search",
                "Uni Pages",
                probe_institution_people_pages(
                    client=client,
                    homepage_url=inst["homepage_url"],
                    institution_name=inst["name"],
                    country=inst["country"],
                    research_field=req.research_field,
                ),
                timeout_s=14.0,
            )
            for inst in resolved_insts[:2]
            if inst.get("homepage_url")
        ]

        gathered = await asyncio.gather(
            oa_task, orcid_task, arxiv_task, pubmed_task, epmc_task, openreview_task, hal_task, github_task, ddg_task, *probe_tasks,
            return_exceptions=True,
        )
        await emit_pipeline_event({"type": "stage", "id": "fanout", "status": "done", "detail": "All 9 academic feeds completed", "elapsed_ms": int((time.perf_counter() - t_fan) * 1000)})

        oa_candidates: list[OpenAlexCandidate] = gathered[0] if isinstance(gathered[0], list) else []
        orcid_contacts: list[ResearcherContact] = gathered[1] if isinstance(gathered[1], list) else []
        arxiv_contacts: list[ResearcherContact] = gathered[2] if isinstance(gathered[2], list) else []
        pubmed_contacts: list[ResearcherContact] = gathered[3] if isinstance(gathered[3], list) else []
        epmc_contacts: list[ResearcherContact] = gathered[4] if isinstance(gathered[4], list) else []
        openreview_contacts: list[ResearcherContact] = gathered[5] if isinstance(gathered[5], list) else []
        hal_contacts: list[ResearcherContact] = gathered[6] if isinstance(gathered[6], list) else []
        github_contacts: list[ResearcherContact] = gathered[7] if isinstance(gathered[7], list) else []
        ddg_urls: list[tuple[str, str]] = gathered[8] if isinstance(gathered[8], list) else []

        probed_contacts: list[ResearcherContact] = []
        for item in gathered[9:]:
            if isinstance(item, list):
                probed_contacts.extend(item)

        # Fetch and parse discovered university / lab pages
        candidate_urls: list[str] = []
        seen_urls: set[str] = set()
        for _, u in ddg_urls:
            if u in seen_urls:
                continue
            if url_matches_us_or_eu(u, country_codes):
                seen_urls.add(u)
                candidate_urls.append(u)
            if len(candidate_urls) >= 10:
                break

        t_crawl = time.perf_counter()
        await emit_pipeline_event({"type": "stage", "id": "crawl", "status": "running", "detail": f"Parsing {len(candidate_urls)} university directories & {len(oa_candidates)} OpenAlex researcher profiles"})
        await _emit(progress_cb, f"Inspecting {len(candidate_urls)} academic directory/profile pages & {len(oa_candidates)} OpenAlex researchers...")

        page_sem = asyncio.Semaphore(6)

        async def _scrape_url(url: str) -> list[ResearcherContact]:
            async with page_sem:
                html = await fetch_html(client, url)
                if not html:
                    return []
                default_inst = req.institution.strip() or (resolved_insts[0]["name"] if resolved_insts else "")
                return parse_academic_page(
                    html=html,
                    page_url=url,
                    default_institution=default_inst,
                    default_country=infer_country_from_host(url),
                    research_field_hint=req.research_field,
                )

        scraped_lists = await asyncio.gather(*[_scrape_url(u) for u in candidate_urls], return_exceptions=True)
        web_contacts: list[ResearcherContact] = []
        for lst in scraped_lists:
            if isinstance(lst, list):
                web_contacts.extend(lst)

        # Pre-fetch top unique arXiv and OA papers once in parallel so all co-authors share cached emails
        enrich_sem = asyncio.Semaphore(20)
        oa_cache: dict[str, tuple[list[str], str, str]] = {}
        oa_lock = asyncio.Lock()
        arxiv_cache: dict[str, tuple[list[str], str]] = {}
        arxiv_lock = asyncio.Lock()
        oa_candidates_sorted = sorted(
            oa_candidates,
            key=lambda c: (
                0 if c.inline_email else 1,
                0 if c.arxiv_id else 1,
                0 if c.oa_pdf_url else 1,
                0 if c.orcid else 1,
            ),
        )
        oa_slice = oa_candidates_sorted[:110]

        unique_arxiv_ids = list(dict.fromkeys(c.arxiv_id for c in oa_slice if c.arxiv_id))[:16]
        unique_oa_urls = list(dict.fromkeys(c.oa_pdf_url for c in oa_slice if c.oa_pdf_url and "arxiv.org" not in c.oa_pdf_url.lower()))[:14]

        prefetch_sem = asyncio.Semaphore(16)

        async def _pre_ax(aid: str) -> None:
            async with prefetch_sem:
                await fetch_arxiv_paper_emails(client, aid, cache=arxiv_cache, lock=arxiv_lock)

        async def _pre_oa(u: str) -> None:
            async with prefetch_sem:
                await _fetch_oa_url_emails(client, u, oa_cache, oa_lock)

        pre_tasks = [asyncio.create_task(_pre_ax(a)) for a in unique_arxiv_ids] + [asyncio.create_task(_pre_oa(u)) for u in unique_oa_urls]
        if pre_tasks:
            await _emit(progress_cb, f"Extracting author emails from {len(pre_tasks)} open-access & arXiv papers...")
            _, pend_pre = await asyncio.wait(pre_tasks, timeout=11.0)
            for p in pend_pre:
                p.cancel()

        async def _guarded_enrich(cand: OpenAlexCandidate, allow_web: bool) -> ResearcherContact | None:
            try:
                return await asyncio.wait_for(
                    _enrich_openalex_candidate(
                        client=client,
                        cand=cand,
                        country_codes=country_codes,
                        sem=enrich_sem,
                        oa_cache=oa_cache,
                        oa_lock=oa_lock,
                        arxiv_cache=arxiv_cache,
                        arxiv_lock=arxiv_lock,
                        allow_web_lookup=allow_web,
                    ),
                    timeout=7.0,
                )
            except Exception:
                return None

        oa_tasks = [asyncio.create_task(_guarded_enrich(c, False)) for c in oa_slice]
        done_tasks, pending_tasks = await asyncio.wait(oa_tasks, timeout=11.0)
        for p in pending_tasks:
            p.cancel()
        oa_enriched = []
        for dt in done_tasks:
            try:
                oa_enriched.append(dt.result())
            except Exception:
                pass

        # Combine, deduplicate, and filter
        merged: dict[tuple[str, str], ResearcherContact] = {}
        all_raw: list[ResearcherContact] = []
        all_raw.extend(probed_contacts)
        all_raw.extend(web_contacts)
        all_raw.extend(orcid_contacts)
        all_raw.extend(arxiv_contacts)
        all_raw.extend(openreview_contacts)
        all_raw.extend(hal_contacts)
        all_raw.extend(github_contacts)
        all_raw.extend(pubmed_contacts)
        all_raw.extend(epmc_contacts)
        for item in oa_enriched:
            if isinstance(item, ResearcherContact):
                all_raw.append(item)

        inst_domains = []
        for inst in resolved_insts:
            hp = inst.get("homepage_url") or ""
            if hp:
                host = hp.split("://", 1)[-1].split("/", 1)[0].lower()
                for prefix in ("www.", "web.", "home."):
                    if host.startswith(prefix):
                        host = host[len(prefix):]
                inst_domains.append((host, inst.get("name") or ""))

        for contact in all_raw:
            if contact.role_category not in selected_roles:
                continue
            if contact.email and not email_matches_target_country(contact.email, country_codes, allow_verified_org=True):
                contact.email = ""
            if req.institution.strip():
                inst_q = req.institution.strip().lower()
                matched = (
                    inst_q in contact.institution.lower()
                    or inst_q in contact.source_url.lower()
                    or any(i["name"].lower() in contact.institution.lower() for i in resolved_insts)
                )
                if not matched:
                    for dom, full_name in inst_domains:
                        if dom and (dom in contact.institution.lower() or dom in contact.email.lower() or dom in contact.source_url.lower()):
                            matched = True
                            if full_name and "." in contact.institution:
                                contact.institution = full_name
                            break
                if not matched:
                    continue
            # Deduplicate by normalized name + country (merges e.g. MIT + MIT Media Lab for the same person)
            key = (contact.name.strip().lower(), contact.country.strip().lower())
            if key in merged:
                merged[key] = _merge_contact(merged[key], contact)
            else:
                merged[key] = contact

        results = list(merged.values())
        if req.only_with_email:
            results = [r for r in results if r.email]

        # Prioritize entries with verified academic email, then university pages, then PhD students/scholars
        role_priority = {
            "PhD Student": 0,
            "Research Scholar": 1,
            "PhD Graduate in Academia": 2,
        }
        results.sort(
            key=lambda r: (
                0 if r.email else 1,
                0 if r.source_type == "university_page" else 1,
                role_priority.get(r.role_category, 3),
                r.name.lower(),
            )
        )

        final_results = results[: req.max_results]
        await emit_pipeline_event({"type": "stage", "id": "crawl", "status": "done", "detail": f"Extracted & deduplicated {len(final_results)} researchers across university pages & papers", "elapsed_ms": int((time.perf_counter() - t_crawl) * 1000)})

        # Verify MX records concurrently for all extracted emails (cached per domain)
        emails_to_check = [r for r in final_results if r.email]
        t_ver = time.perf_counter()
        await emit_pipeline_event({"type": "stage", "id": "verify", "status": "running", "detail": f"Checking syntax & live DNS MX records for {len(emails_to_check)} emails"})
        if emails_to_check:
            await _emit(progress_cb, f"Verifying mail servers (DNS MX) for {len(emails_to_check)} extracted emails...")
            mx_cache: dict[str, tuple[bool, list[str]]] = {}
            ver_sem = asyncio.Semaphore(25)

            async def _verify_one(contact: ResearcherContact) -> None:
                async with ver_sem:
                    vres = await verify_email(
                        contact.email,
                        client=client,
                        mx_cache=mx_cache,
                        check_smtp=False,
                        check_public=False,
                        known_source_url=contact.source_url,
                    )
                    if not vres.mx_valid:
                        contact.email = ""
                        contact.email_status = ""
                        contact.email_mx_valid = None
                        contact.email_detail = ""
                    else:
                        contact.email_status = vres.status
                        contact.email_mx_valid = vres.mx_valid
                        contact.email_detail = vres.detail

            await asyncio.gather(*[_verify_one(c) for c in emails_to_check], return_exceptions=True)
            if req.only_with_email:
                final_results = [r for r in final_results if r.email]
            final_results.sort(
                key=lambda r: (
                    0 if (r.email and r.email_mx_valid) else (1 if r.email else 2),
                    0 if r.source_type == "university_page" else 1,
                    role_priority.get(r.role_category, 3),
                    r.name.lower(),
                )
            )

        email_cnt = sum(1 for r in final_results if r.email)
        mx_cnt = sum(1 for r in final_results if r.email_mx_valid)
        await emit_pipeline_event({"type": "stage", "id": "verify", "status": "done", "detail": f"Verified {mx_cnt}/{email_cnt} extracted emails against live MX", "elapsed_ms": int((time.perf_counter() - t_ver) * 1000)})
        await _emit(progress_cb, f"Done: {len(final_results)} researchers found ({email_cnt} emails, {mx_cnt} MX-verified).")
        return final_results
