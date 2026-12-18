from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from academic_bot.auth import (
    create_access_token,
    get_current_user_optional,
    get_current_user_required,
    hash_password,
    verify_password,
)
from academic_bot.business.engine import run_business_search
from academic_bot.business.models import BUSINESS_CATEGORIES, COMPANY_SIZES, BusinessSearchRequest
from academic_bot.business.query_parser import parse_business_query
from academic_bot.business.sources.optional_paid import active_optional_providers
from academic_bot.config import get_settings
from academic_bot.db import SavedLead, SearchJob, User, get_db, get_session_factory, init_db
from academic_bot.engine import run_search
from academic_bot.exports import build_csv_bytes, build_excel_bytes
from academic_bot.geo import EU27_COUNTRIES
from academic_bot.models import ExportRequest, SearchRequest
from academic_bot.query_parser import parse_natural_query
from academic_bot.rate_limit import enforce_rate_limit
from academic_bot.telemetry import reset_pipeline_emitter, set_pipeline_emitter
from academic_bot.verifier import verify_email

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("scholarscout")

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


settings = get_settings()
app = FastAPI(
    title="ScholarScout — Academic & Business Contact Platform",
    description="Dual-mode US/EU academic researcher & B2B lead discovery platform with live email verification.",
    version=settings.app_version,
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()] or ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class PromptRequest(BaseModel):
    prompt: str
    only_with_email: bool = False
    max_results: int = 200


class AgentPlanRequest(BaseModel):
    prompt: str
    preferred_mode: str = "auto"  # auto | academic | business
    only_with_email: bool = False
    max_results: int = 120


class VerifyEmailRequest(BaseModel):
    email: str
    check_smtp: bool = True


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=6)
    full_name: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


class UniversalExportRequest(BaseModel):
    mode: str = "academic"
    results: list[dict[str, Any]]


class JobCreateRequest(BaseModel):
    mode: str = "academic"
    academic_query: SearchRequest | None = None
    business_query: BusinessSearchRequest | None = None


class LeadCreateRequest(BaseModel):
    mode: str = "business"
    name: str
    designation: str = ""
    organization: str = ""
    category: str = ""
    email: str = ""
    email_status: str = ""
    profile_url: str = ""
    website: str = ""
    location: str = ""
    source_url: str = ""
    confidence: str = ""
    confidence_score: float = 0.0
    notes: str = ""
    raw_json: dict[str, Any] = Field(default_factory=dict)


class BulkLeadCreateRequest(BaseModel):
    leads: list[LeadCreateRequest]


def _save_completed_job(
    user_id: int | None,
    mode: str,
    summary: str,
    query_dict: dict[str, Any],
    results_dicts: list[dict[str, Any]],
    with_email_count: int,
) -> str:
    job_id = str(uuid.uuid4())[:12]
    try:
        db = get_session_factory()()
        try:
            job = SearchJob(
                id=job_id,
                user_id=user_id,
                mode=mode,
                summary=summary[:490],
                query_json=json.dumps(query_dict),
                status="completed",
                progress_message="Completed",
                total_found=len(results_dicts),
                with_email_count=with_email_count,
                results_json=json.dumps(results_dicts),
                completed_at=datetime.now(timezone.utc),
            )
            db.add(job)
            db.commit()
        finally:
            db.close()
    except Exception as exc:
        logger.warning("Failed to record search history: %s", exc)
    return job_id


@app.get("/", response_class=HTMLResponse)
@app.get("/workspace", response_class=HTMLResponse)
@app.get("/how-to-use", response_class=HTMLResponse)
@app.get("/how-to-use/dashboard", response_class=HTMLResponse)
@app.get("/how-to-use/prototypes", response_class=HTMLResponse)
@app.get("/how-to-use/setup", response_class=HTMLResponse)
@app.get("/login", response_class=HTMLResponse)
@app.get("/register", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@app.get("/api/health")
async def health() -> dict:
    db_ok = True
    try:
        init_db()
    except Exception:
        db_ok = False
    return {
        "status": "ok",
        "version": get_settings().app_version,
        "database": "ok" if db_ok else "error",
        "environment": get_settings().environment,
    }


@app.get("/api/config/capabilities")
async def get_capabilities() -> dict:
    s = get_settings()
    return {
        "auth_required": s.auth_required,
        "database_backend": "postgresql" if "postgres" in s.normalized_database_url else "sqlite",
        "optional_paid_providers": active_optional_providers(),
        "business_categories": BUSINESS_CATEGORIES,
        "company_sizes": COMPANY_SIZES,
    }


@app.get("/api/countries")
async def list_countries() -> dict:
    eu_list = sorted(EU27_COUNTRIES.values())
    return {
        "presets": ["All (US + EU)", "United States", "European Union"],
        "eu_countries": eu_list,
    }


@app.get("/api/prototypes")
async def list_prototypes() -> dict:
    return {
        "prototypes": [
            {
                "id": "mit-mech-interp",
                "mode": "academic",
                "badge": "Academic · US University",
                "title": "MIT Mechanistic Interpretability Researchers",
                "summary": "Resolves MIT + CSAIL/Media Lab aliases, scans OpenAlex, ORCID, arXiv papers, and MIT people directories, then verifies MX records.",
                "prompt": "Find PhD students and research scholars working on mechanistic interpretability at MIT",
                "preset": {
                    "research_field": "mechanistic interpretability",
                    "country": "United States",
                    "institution": "MIT",
                    "roles": ["PhD Student", "PhD Graduate in Academia", "Research Scholar"],
                    "max_results": 120,
                },
                "pipeline": [
                    {"stage": "Intent & Alias Planner", "detail": "Expands 'MIT' -> Massachusetts Institute of Technology + mit.edu domain"},
                    {"stage": "9-Source Academic Fan-Out", "detail": "Queries OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL EU, GitHub & uni pages"},
                    {"stage": "Paper & Directory Extractor", "detail": "Extracts author headers & faculty mailto links without fabricating missing emails"},
                    {"stage": "Live DNS MX Verification", "detail": "Checks live MX records on mit.edu / csail.mit.edu before ranking"},
                ],
                "sample_rows": [
                    {"name": "Wes Gurnee", "role": "PhD Student", "org": "Massachusetts Institute of Technology", "email": "wesg@mit.edu", "status": "Valid · MX OK", "source": "arxiv.org/html/2401.12181"},
                    {"name": "Shashata Sawmya", "role": "Graduate Research Assistant", "org": "MIT", "email": "", "status": "Unlisted (blank)", "source": "doi.org/10.1101/2025.11.19"},
                ],
            },
            {
                "id": "ca-ai-founders",
                "mode": "business",
                "badge": "Business · B2B Discovery",
                "title": "California AI Startup Founders & Seed CEOs",
                "summary": "Discovers AI startup founders across Y Combinator, Hacker News, GitHub Orgs, and company /team pages with MX verification.",
                "prompt": "Find 50 founders of AI startups in California",
                "preset": {
                    "industry": "Startups",
                    "subcategory": "AI",
                    "country": "United States",
                    "state": "California",
                    "city": "",
                    "job_title": "Founder",
                    "limit": 50,
                },
                "pipeline": [
                    {"stage": "B2B Intent Decomposition", "detail": "Sets industry='Startups', subcategory='AI', state='California', title='Founder'"},
                    {"stage": "Directory & Registry Fan-Out", "detail": "Queries YC directory, HN Algolia startups, GitHub Orgs, OpenAlex Corp & GLEIF"},
                    {"stage": "Company Team Page Crawler", "detail": "Scans /team, /about, and /contact pages for publicly posted executive emails"},
                    {"stage": "MX & Confidence Scoring", "detail": "Validates domain mail exchangers and ranks High/Medium/Low confidence leads"},
                ],
                "sample_rows": [
                    {"name": "Sarah Jenkins", "role": "Co-Founder & CEO", "org": "Acme Cloud AI", "email": "sarah@acmecloud.ai", "status": "Valid · MX OK", "source": "acmecloud.ai/team"},
                    {"name": "Devon Patel", "role": "Founder", "org": "VectorForge Labs", "email": "", "status": "Unlisted (blank)", "source": "ycombinator.com/companies"},
                ],
            },
            {
                "id": "eu-robotics-labs",
                "mode": "academic",
                "badge": "Academic · EU27 Network",
                "title": "EU Robotics & Autonomous Systems Labs",
                "summary": "Targets EU27 institutions (TU Munich, ETH/INRIA/Politecnico) via HAL EU, EuropePMC, OpenAlex, and European university directories.",
                "prompt": "Find PhD students and postdocs working on robotics at TU Munich or INRIA in European Union",
                "preset": {
                    "research_field": "robotics",
                    "country": "European Union",
                    "institution": "TU Munich",
                    "roles": ["PhD Student", "PhD Graduate in Academia", "Research Scholar"],
                    "max_results": 100,
                },
                "pipeline": [
                    {"stage": "EU27 Geo & Host Resolution", "detail": "Enforces EU27 country codes & European academic ccTLDs (.de, .fr, .it, .nl, .eu)"},
                    {"stage": "European Repository Sync", "detail": "Prioritizes HAL EU, EuropePMC, OpenAlex EU institutions & university pages"},
                    {"stage": "Obfuscated Email Parser", "detail": "Decodes [at]/[dot] patterns on department directories safely"},
                    {"stage": "Institutional MX Check", "detail": "Verifies institutional MX servers (tum.de, inria.fr) and removes dead domains"},
                ],
                "sample_rows": [
                    {"name": "Hector Kohler", "role": "PhD Student", "org": "INRIA (France)", "email": "hector.kohler@inria.fr", "status": "Valid · MX OK", "source": "arxiv.org/abs/2503.08322"},
                    {"name": "Elena Conti", "role": "PhD Student", "org": "Politecnico di Milano", "email": "elena.conti@polimi.it", "status": "Valid · MX OK", "source": "deib.polimi.it/people"},
                ],
            },
            {
                "id": "domain-verify-lab",
                "mode": "business",
                "badge": "Verification & Domain Scan",
                "title": "Direct Company Domain & Email Verification Lab",
                "summary": "Combines direct website leadership scanning with syntax, DNS-over-HTTPS MX, mail provider fingerprinting, and ORCID/public evidence checks.",
                "prompt": "Find leadership contacts at stripe.com",
                "preset": {
                    "industry": "SaaS and Technology",
                    "subcategory": "",
                    "company_name": "stripe.com",
                    "job_title": "CEO, CTO, Founder",
                    "limit": 25,
                },
                "pipeline": [
                    {"stage": "Direct Domain Targeting", "detail": "Targets stripe.com /leadership, /about, /press, and /team endpoints"},
                    {"stage": "Public Record Cross-Check", "detail": "Matches found addresses against SEC EDGAR, GLEIF, and public web mentions"},
                    {"stage": "DNS-over-HTTPS MX & Provider", "detail": "Identifies mail host provider (Google Workspace, Microsoft 365, Proofpoint, etc.)"},
                    {"stage": "Catch-All-Aware Verdict", "detail": "Flags Verified Public + MX, Valid MX, Catch-All/Policy-Blocked, or Unlisted"},
                ],
                "sample_rows": [
                    {"name": "Pat Pataranutaporn", "role": "Researcher (Verify Lab)", "org": "MIT Media Lab", "email": "patpat@media.mit.edu", "status": "Verified · Public + MX", "source": "orcid.org/0000-0002-1879-7340"},
                ],
            },
        ]
    }


# ---------------- AUTH ----------------
@app.post("/api/auth/register")
async def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> dict:
    init_db()
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@", 1)[1]:
        raise HTTPException(status_code=400, detail="Valid email address required")
    existing = db.query(User).filter(User.email == email).first()
    if existing:
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(user.id, user.email)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name},
    }


@app.post("/api/auth/login")
async def login(payload: LoginRequest, db: Session = Depends(get_db)) -> dict:
    init_db()
    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    token = create_access_token(user.id, user.email)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name},
    }


@app.get("/api/auth/me")
async def auth_me(user: User = Depends(get_current_user_required)) -> dict:
    return {"id": user.id, "email": user.email, "full_name": user.full_name}


# ---------------- ACADEMIC & AGENT PLANNING ----------------
def _classify_prompt_mode(prompt: str, preferred_mode: str) -> str:
    if preferred_mode in ("academic", "business"):
        return preferred_mode
    low = (prompt or "").lower()
    biz_hits = sum(1 for k in ("founder", "ceo", "cto", "cfo", "startup", "company", "companies", "saas", "fintech", "b2b", "leads", "ecommerce", "e-commerce", "real estate", "marketing", "california", "london", ".com", ".ai", ".io") if k in low)
    acad_hits = sum(1 for k in ("phd", "postdoc", "university", "professor", "scholar", "researcher", "research", "lab", "mit", "stanford", "harvard", "arxiv", "european union", "eu") if k in low)
    return "business" if biz_hits > acad_hits else "academic"


@app.post("/api/agent/plan", dependencies=[Depends(enforce_rate_limit)])
async def agent_plan(
    payload: AgentPlanRequest,
    user: User | None = Depends(get_current_user_optional),
) -> dict:
    mode = _classify_prompt_mode(payload.prompt, payload.preferred_mode)
    if mode == "business":
        req = parse_business_query(payload.prompt)
        if payload.only_with_email:
            req.only_with_email = True
        if payload.max_results:
            req.limit = min(max(payload.max_results, 1), 200)
        steps = [
            {"id": "plan", "title": "Decompose B2B intent", "detail": f"Industry: {req.industry} · Role: {req.job_title or 'Decision-makers'} · Location: {req.city or req.state or req.country or 'Global'}"},
            {"id": "fanout", "title": "Query 7 B2B directories & registries", "detail": "YC Directory, HN Startups, GitHub Orgs, OpenAlex Corp, GLEIF, SEC EDGAR, optional APIs"},
            {"id": "crawl", "title": "Crawl company team & about pages", "detail": "Scans public /team, /about, /leadership, /contact pages for listed emails"},
            {"id": "verify", "title": "Verify DNS MX & score confidence", "detail": "Deduplicates by person + company host, verifies live MX, ranks confidence"},
        ]
        return {
            "mode": "business",
            "query": req.model_dump(),
            "steps": steps,
            "sources": ["YC Directory", "HN Startups", "GitHub Orgs", "OpenAlex Corp", "GLEIF Registry", "SEC EDGAR", "Company Pages"],
        }

    req_a = parse_natural_query(payload.prompt)
    req_a.only_with_email = payload.only_with_email
    req_a.max_results = min(max(payload.max_results, 1), 200)
    steps = [
        {"id": "plan", "title": "Resolve institution & research intent", "detail": f"Field: {req_a.research_field} · Geo: {req_a.country} · Institution: {req_a.institution or 'All US/EU'}"},
        {"id": "fanout", "title": "Query 9 open academic sources", "detail": "OpenAlex, ORCID, arXiv, PubMed, EuropePMC, OpenReview, HAL EU, GitHub & Uni Directories"},
        {"id": "crawl", "title": "Extract paper & directory emails", "detail": "Parses arXiv headers, OA PDFs, ORCID links, and faculty directories (zero guesswork)"},
        {"id": "verify", "title": "Verify institutional DNS MX", "detail": "Checks syntax, target country rules, and live DNS MX servers before export"},
    ]
    return {
        "mode": "academic",
        "query": req_a.model_dump(),
        "steps": steps,
        "sources": ["OpenAlex", "ORCID", "arXiv", "PubMed", "EuropePMC", "OpenReview", "HAL EU", "GitHub", "Uni Pages"],
    }


@app.post("/api/parse")
async def parse_prompt(
    payload: PromptRequest,
    user: User | None = Depends(get_current_user_optional),
) -> SearchRequest:
    req = parse_natural_query(payload.prompt)
    req.only_with_email = payload.only_with_email
    req.max_results = payload.max_results
    return req


@app.post("/api/search", dependencies=[Depends(enforce_rate_limit)])
async def search_contacts(
    req: SearchRequest,
    user: User | None = Depends(get_current_user_optional),
) -> dict:
    results = await run_search(req)
    with_email = sum(1 for r in results if r.email)
    dumped = [r.model_dump() for r in results]
    summary = f"{req.research_field or 'Any'} · {req.country} {req.institution}".strip()
    _save_completed_job(user.id if user else None, "academic", summary, req.model_dump(), dumped, with_email)
    return {
        "count": len(results),
        "with_email_count": with_email,
        "results": dumped,
    }


@app.post("/api/search/stream", dependencies=[Depends(enforce_rate_limit)])
async def search_contacts_stream(
    req: SearchRequest,
    user: User | None = Depends(get_current_user_optional),
) -> StreamingResponse:
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def progress_cb(msg: str) -> None:
        await queue.put(json.dumps({"type": "log", "message": msg}))

    async def event_cb(evt: dict[str, Any]) -> None:
        await queue.put(json.dumps(evt))

    async def worker() -> None:
        token = set_pipeline_emitter(event_cb)
        try:
            results = await run_search(req, progress_cb=progress_cb)
            with_email = sum(1 for r in results if r.email)
            mx_verified = sum(1 for r in results if r.email_mx_valid)
            dumped = [r.model_dump() for r in results]
            summary = f"{req.research_field or 'Any'} · {req.country} {req.institution}".strip()
            _save_completed_job(user.id if user else None, "academic", summary, req.model_dump(), dumped, with_email)
            await queue.put(
                json.dumps(
                    {
                        "type": "result",
                        "count": len(results),
                        "with_email_count": with_email,
                        "mx_verified_count": mx_verified,
                        "results": dumped,
                    }
                )
            )
        except Exception as exc:
            await queue.put(json.dumps({"type": "error", "message": str(exc)}))
        finally:
            reset_pipeline_emitter(token)
            await queue.put(None)

    asyncio.create_task(worker())

    async def event_stream():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield f"data: {item}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ---------------- BUSINESS MODE ----------------
@app.get("/api/business/categories")
async def list_business_categories() -> dict:
    return {"categories": BUSINESS_CATEGORIES, "company_sizes": COMPANY_SIZES}


@app.post("/api/business/parse")
async def parse_business_prompt(
    payload: PromptRequest,
    user: User | None = Depends(get_current_user_optional),
) -> BusinessSearchRequest:
    req = parse_business_query(payload.prompt)
    if payload.only_with_email:
        req.only_with_email = True
    return req


@app.post("/api/business/search", dependencies=[Depends(enforce_rate_limit)])
async def business_search(
    req: BusinessSearchRequest,
    user: User | None = Depends(get_current_user_optional),
) -> dict:
    results = await run_business_search(req)
    with_email = sum(1 for r in results if r.business_email)
    dumped = [r.model_dump() for r in results]
    summary = " · ".join(p for p in (req.job_title, req.subcategory or req.industry, req.company_name, req.city or req.state or req.country) if p) or "Business Search"
    _save_completed_job(user.id if user else None, "business", summary, req.model_dump(), dumped, with_email)
    return {
        "count": len(results),
        "with_email_count": with_email,
        "results": dumped,
    }


@app.post("/api/business/search/stream", dependencies=[Depends(enforce_rate_limit)])
async def business_search_stream(
    req: BusinessSearchRequest,
    user: User | None = Depends(get_current_user_optional),
) -> StreamingResponse:
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def progress_cb(msg: str) -> None:
        await queue.put(json.dumps({"type": "log", "message": msg}))

    async def event_cb(evt: dict[str, Any]) -> None:
        await queue.put(json.dumps(evt))

    async def worker() -> None:
        token = set_pipeline_emitter(event_cb)
        try:
            results = await run_business_search(req, progress_cb=progress_cb)
            with_email = sum(1 for r in results if r.business_email)
            mx_verified = sum(1 for r in results if r.email_mx_valid)
            dumped = [r.model_dump() for r in results]
            summary = " · ".join(p for p in (req.job_title, req.subcategory or req.industry, req.company_name, req.city or req.state or req.country) if p) or "Business Search"
            _save_completed_job(user.id if user else None, "business", summary, req.model_dump(), dumped, with_email)
            await queue.put(
                json.dumps(
                    {
                        "type": "result",
                        "count": len(results),
                        "with_email_count": with_email,
                        "mx_verified_count": mx_verified,
                        "results": dumped,
                    }
                )
            )
        except Exception as exc:
            await queue.put(json.dumps({"type": "error", "message": str(exc)}))
        finally:
            reset_pipeline_emitter(token)
            await queue.put(None)

    asyncio.create_task(worker())

    async def event_stream():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield f"data: {item}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ---------------- BACKGROUND JOBS & HISTORY ----------------
async def _execute_background_job(job_id: str, req: JobCreateRequest) -> None:
    factory = get_session_factory()
    db = factory()
    try:
        job = db.query(SearchJob).filter(SearchJob.id == job_id).first()
        if not job:
            return
        job.status = "running"
        job.progress_message = "Starting background discovery..."
        db.commit()
    finally:
        db.close()

    async def _update_progress(msg: str) -> None:
        d = factory()
        try:
            j = d.query(SearchJob).filter(SearchJob.id == job_id).first()
            if j:
                j.progress_message = msg[:490]
                d.commit()
        finally:
            d.close()

    try:
        if req.mode == "business":
            bq = req.business_query or BusinessSearchRequest()
            results = await run_business_search(bq, progress_cb=_update_progress)
            with_email = sum(1 for r in results if r.business_email)
        else:
            aq = req.academic_query or SearchRequest()
            results = await run_search(aq, progress_cb=_update_progress)
            with_email = sum(1 for r in results if r.email)

        dumped = [r.model_dump() for r in results]
        d = factory()
        try:
            j = d.query(SearchJob).filter(SearchJob.id == job_id).first()
            if j:
                j.status = "completed"
                j.progress_message = f"Completed: {len(dumped)} contacts ({with_email} with email)"
                j.total_found = len(dumped)
                j.with_email_count = with_email
                j.results_json = json.dumps(dumped)
                j.completed_at = datetime.now(timezone.utc)
                d.commit()
        finally:
            d.close()
    except Exception as exc:
        d = factory()
        try:
            j = d.query(SearchJob).filter(SearchJob.id == job_id).first()
            if j:
                j.status = "failed"
                j.error_message = str(exc)
                j.progress_message = f"Failed: {exc}"
                j.completed_at = datetime.now(timezone.utc)
                d.commit()
        finally:
            d.close()


@app.post("/api/jobs", dependencies=[Depends(enforce_rate_limit)])
async def create_background_job(
    payload: JobCreateRequest,
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    job_id = str(uuid.uuid4())[:12]
    if payload.mode == "business":
        q_dict = (payload.business_query or BusinessSearchRequest()).model_dump()
        summary = " · ".join(p for p in (q_dict.get("job_title"), q_dict.get("subcategory") or q_dict.get("industry"), q_dict.get("company_name"), q_dict.get("city") or q_dict.get("state") or q_dict.get("country")) if p) or "Business Job"
    else:
        q_dict = (payload.academic_query or SearchRequest()).model_dump()
        summary = f"{q_dict.get('research_field') or 'Any'} · {q_dict.get('country')} {q_dict.get('institution')}".strip()

    job = SearchJob(
        id=job_id,
        user_id=user.id if user else None,
        mode=payload.mode,
        summary=summary[:490],
        query_json=json.dumps(q_dict),
        status="queued",
        progress_message="Queued",
    )
    db.add(job)
    db.commit()
    asyncio.create_task(_execute_background_job(job_id, payload))
    return {"id": job_id, "status": "queued", "summary": job.summary, "mode": job.mode}


@app.get("/api/jobs")
@app.get("/api/history")
async def list_jobs_and_history(
    limit: int = 30,
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    q = db.query(SearchJob)
    if user:
        q = q.filter(SearchJob.user_id == user.id)
    else:
        q = q.filter(SearchJob.user_id.is_(None))
    rows = q.order_by(SearchJob.created_at.desc()).limit(min(limit, 100)).all()
    return {
        "items": [
            {
                "id": r.id,
                "mode": r.mode,
                "summary": r.summary,
                "status": r.status,
                "progress_message": r.progress_message,
                "total_found": r.total_found,
                "with_email_count": r.with_email_count,
                "created_at": r.created_at.isoformat() if r.created_at else "",
                "completed_at": r.completed_at.isoformat() if r.completed_at else "",
            }
            for r in rows
        ]
    }


@app.get("/api/jobs/{job_id}")
async def get_job_detail(
    job_id: str,
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    job = db.query(SearchJob).filter(SearchJob.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.user_id is not None and (not user or user.id != job.user_id):
        raise HTTPException(status_code=403, detail="Forbidden")
    return {
        "id": job.id,
        "mode": job.mode,
        "summary": job.summary,
        "status": job.status,
        "progress_message": job.progress_message,
        "total_found": job.total_found,
        "with_email_count": job.with_email_count,
        "query": json.loads(job.query_json or "{}"),
        "results": json.loads(job.results_json or "[]"),
        "error_message": job.error_message,
        "created_at": job.created_at.isoformat() if job.created_at else "",
        "completed_at": job.completed_at.isoformat() if job.completed_at else "",
    }


# ---------------- SAVED LEADS ----------------
@app.get("/api/leads")
async def list_saved_leads(
    mode: str = "",
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    q = db.query(SavedLead)
    if user:
        q = q.filter(SavedLead.user_id == user.id)
    else:
        q = q.filter(SavedLead.user_id.is_(None))
    if mode in ("academic", "business"):
        q = q.filter(SavedLead.mode == mode)
    rows = q.order_by(SavedLead.created_at.desc()).limit(500).all()
    return {
        "count": len(rows),
        "leads": [
            {
                "id": l.id,
                "mode": l.mode,
                "name": l.name,
                "designation": l.designation,
                "organization": l.organization,
                "category": l.category,
                "email": l.email,
                "email_status": l.email_status,
                "profile_url": l.profile_url,
                "website": l.website,
                "location": l.location,
                "source_url": l.source_url,
                "confidence": l.confidence,
                "confidence_score": l.confidence_score,
                "notes": l.notes,
                "created_at": l.created_at.isoformat() if l.created_at else "",
            }
            for l in rows
        ],
    }


@app.post("/api/leads")
async def save_single_lead(
    payload: LeadCreateRequest,
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    uid = user.id if user else None
    # Prevent duplicate saves by (user_id, name, organization, email)
    existing = (
        db.query(SavedLead)
        .filter(
            SavedLead.user_id == uid,
            SavedLead.name == payload.name,
            SavedLead.organization == payload.organization,
        )
        .first()
    )
    if existing:
        if not existing.email and payload.email:
            existing.email = payload.email
            existing.email_status = payload.email_status
            db.commit()
        return {"id": existing.id, "saved": True, "duplicate": True}

    lead = SavedLead(
        user_id=uid,
        mode=payload.mode,
        name=payload.name[:250],
        designation=payload.designation[:250],
        organization=payload.organization[:250],
        category=payload.category[:250],
        email=payload.email[:250],
        email_status=payload.email_status[:60],
        profile_url=payload.profile_url[:990],
        website=payload.website[:990],
        location=payload.location[:250],
        source_url=payload.source_url[:990],
        confidence=payload.confidence[:30],
        confidence_score=payload.confidence_score,
        notes=payload.notes,
        raw_json=json.dumps(payload.raw_json),
    )
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return {"id": lead.id, "saved": True, "duplicate": False}


@app.post("/api/leads/bulk")
async def save_bulk_leads(
    payload: BulkLeadCreateRequest,
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    uid = user.id if user else None
    added = 0
    for item in payload.leads:
        existing = (
            db.query(SavedLead)
            .filter(
                SavedLead.user_id == uid,
                SavedLead.name == item.name,
                SavedLead.organization == item.organization,
            )
            .first()
        )
        if existing:
            continue
        db.add(
            SavedLead(
                user_id=uid,
                mode=item.mode,
                name=item.name[:250],
                designation=item.designation[:250],
                organization=item.organization[:250],
                category=item.category[:250],
                email=item.email[:250],
                email_status=item.email_status[:60],
                profile_url=item.profile_url[:990],
                website=item.website[:990],
                location=item.location[:250],
                source_url=item.source_url[:990],
                confidence=item.confidence[:30],
                confidence_score=item.confidence_score,
                notes=item.notes,
                raw_json=json.dumps(item.raw_json),
            )
        )
        added += 1
    db.commit()
    return {"saved_count": added}


@app.delete("/api/leads/{lead_id}")
async def delete_saved_lead(
    lead_id: int,
    user: User | None = Depends(get_current_user_optional),
    db: Session = Depends(get_db),
) -> dict:
    init_db()
    lead = db.query(SavedLead).filter(SavedLead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")
    if lead.user_id is not None and (not user or user.id != lead.user_id):
        raise HTTPException(status_code=403, detail="Forbidden")
    db.delete(lead)
    db.commit()
    return {"deleted": True, "id": lead_id}


# ---------------- VERIFY & EXPORTS ----------------
@app.post("/api/verify-email", dependencies=[Depends(enforce_rate_limit)])
async def verify_single_email(
    payload: VerifyEmailRequest,
    user: User | None = Depends(get_current_user_optional),
) -> dict:
    res = await verify_email(payload.email, check_smtp=payload.check_smtp, check_public=True)
    return {
        "email": res.email,
        "status": res.status,
        "syntax_valid": res.syntax_valid,
        "is_academic": res.is_academic,
        "mx_valid": res.mx_valid,
        "mx_hosts": res.mx_hosts,
        "mail_provider": res.mail_provider,
        "smtp_status": res.smtp_status,
        "public_evidence": res.public_evidence,
        "detail": res.detail,
    }


@app.post("/api/export/csv")
async def export_csv(
    payload: ExportRequest,
    user: User | None = Depends(get_current_user_optional),
) -> Response:
    csv_bytes = build_csv_bytes("academic", [r.model_dump() for r in payload.results])
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="academic_contacts.csv"'},
    )


@app.post("/api/export/csv/universal")
async def export_csv_universal(
    payload: UniversalExportRequest,
    user: User | None = Depends(get_current_user_optional),
) -> Response:
    csv_bytes = build_csv_bytes(payload.mode, payload.results)
    fname = "business_leads.csv" if payload.mode == "business" else "academic_contacts.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/export/excel")
async def export_excel(
    payload: UniversalExportRequest,
    user: User | None = Depends(get_current_user_optional),
) -> Response:
    xlsx_bytes = build_excel_bytes(payload.mode, payload.results)
    fname = "business_leads.xlsx" if payload.mode == "business" else "academic_contacts.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
