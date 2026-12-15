from __future__ import annotations

import asyncio
import csv
import io
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from pydantic import BaseModel

from academic_bot.engine import run_search
from academic_bot.geo import EU27_COUNTRIES
from academic_bot.models import ExportRequest, SearchRequest
from academic_bot.query_parser import parse_natural_query
from academic_bot.verifier import verify_email

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="Academic Contact Finder Bot",
    description="Find US & EU PhD students, academic PhD graduates, and research scholars with publicly listed academic emails.",
    version="0.1.0",
)


class PromptRequest(BaseModel):
    prompt: str
    only_with_email: bool = False
    max_results: int = 200


class VerifyEmailRequest(BaseModel):
    email: str
    check_smtp: bool = True


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(content=html)


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok", "version": "0.2.0"}


@app.get("/api/countries")
async def list_countries() -> dict:
    eu_list = sorted(EU27_COUNTRIES.values())
    return {
        "presets": ["All (US + EU)", "United States", "European Union"],
        "eu_countries": eu_list,
    }


@app.post("/api/parse")
async def parse_prompt(payload: PromptRequest) -> SearchRequest:
    req = parse_natural_query(payload.prompt)
    req.only_with_email = payload.only_with_email
    req.max_results = payload.max_results
    return req


@app.post("/api/search")
async def search_contacts(req: SearchRequest) -> dict:
    results = await run_search(req)
    with_email = sum(1 for r in results if r.email)
    return {
        "count": len(results),
        "with_email_count": with_email,
        "results": [r.model_dump() for r in results],
    }


@app.post("/api/search/stream")
async def search_contacts_stream(req: SearchRequest) -> StreamingResponse:
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def progress_cb(msg: str) -> None:
        await queue.put(json.dumps({"type": "log", "message": msg}))

    async def worker() -> None:
        try:
            results = await run_search(req, progress_cb=progress_cb)
            with_email = sum(1 for r in results if r.email)
            await queue.put(
                json.dumps(
                    {
                        "type": "result",
                        "count": len(results),
                        "with_email_count": with_email,
                        "results": [r.model_dump() for r in results],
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


@app.post("/api/verify-email")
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
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Name",
            "Current Role",
            "Role Category",
            "Institution",
            "Country",
            "Research Area",
            "Academic Email",
            "Email Verification",
            "Source Page",
        ]
    )
    for r in payload.results:
        writer.writerow(
            [
                r.name,
                r.current_role,
                r.role_category,
                r.institution,
                r.country,
                r.research_area,
                r.email,
                r.email_detail or r.email_status,
                r.source_url,
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="academic_contacts.csv"'},
    )
