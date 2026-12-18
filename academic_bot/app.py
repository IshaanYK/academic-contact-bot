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


class PromptRequest(BaseModel):
    prompt: str
    only_with_email: bool = False
    max_results: int = 200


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


# ---------------- ACADEMIC MODE (PRESERVED) ----------------
@app.post("/api/parse")
async def parse_prompt(payload: PromptRequest) -> SearchRequest:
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

    async def worker() -> None:
        try:
            results = await run_search(req, progress_cb=progress_cb)
            with_email = sum(1 for r in results if r.email)
            dumped = [r.model_dump() for r in results]
            summary = f"{req.research_field or 'Any'} · {req.country} {req.institution}".strip()
            _save_completed_job(user.id if user else None, "academic", summary, req.model_dump(), dumped, with_email)
            await queue.put(
                json.dumps(
                    {
                        "type": "result",
                        "count": len(results),
                        "with_email_count": with_email,
                        "results": dumped,
                    }
                )
            )
        except Exception as exc:
            await queue.put(json.dumps({"type": "error", "message": str(exc)}))
        finally:
            await queue.put(None)

    asyncio.create_task(worker())

    async def event_stream():
        while True:
            item = await queue.get()
            if item is None:
                break
            yield f"data: {item}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


# ---------------- BUSINESS MODE (NEW) ----------------
@app.get("/api/business/categories")
async def list_business_categories() -> dict:
    return {"categories": BUSINESS_CATEGORIES, "company_sizes": COMPANY_SIZES}


@app.post("/api/business/parse")
async def parse_business_prompt(payload: PromptRequest) -> BusinessSearchRequest:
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

    async def worker() -> None:
        try:
            results = await run_business_search(req, progress_cb=progress_cb)
            with_email = sum(1 for r in results if r.business_email)
            dumped = [r.model_dump() for r in results]
            summary = " · ".join(p for p in (req.job_title, req.subcategory or req.industry, req.company_name, req.city or req.state or req.country) if p) or "Business Search"
            _save_completed_job(user.id if user else None, "business", summary, req.model_dump(), dumped, with_email)
            await queue.put(
                json.dumps(
                    {
                        "type": "result",
                        "count": len(results),
                        "with_email_count": with_email,
                        "results": dumped,
                    }
                )
            )
        except Exception as exc:
            await queue.put(json.dumps({"type": "error", "message": str(exc)}))
        finally:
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
async def verify_single_email(payload: VerifyEmailRequest) -> dict:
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
async def export_csv(payload: ExportRequest) -> Response:
    csv_bytes = build_csv_bytes("academic", [r.model_dump() for r in payload.results])
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="academic_contacts.csv"'},
    )


@app.post("/api/export/csv/universal")
async def export_csv_universal(payload: UniversalExportRequest) -> Response:
    csv_bytes = build_csv_bytes(payload.mode, payload.results)
    fname = "business_leads.csv" if payload.mode == "business" else "academic_contacts.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.post("/api/export/excel")
async def export_excel(payload: UniversalExportRequest) -> Response:
    xlsx_bytes = build_excel_bytes(payload.mode, payload.results)
    fname = "business_leads.xlsx" if payload.mode == "business" else "academic_contacts.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
