import io
import os
from fastapi import HTTPException
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

from academic_bot.app import app
from academic_bot.business.models import BusinessContact, BusinessSearchRequest
from academic_bot.config import get_settings
from academic_bot.db import init_db, reset_engine
from academic_bot.rate_limit import SlidingWindowRateLimiter


@pytest.fixture()
def isolated_client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_scholarscout.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-ci")
    get_settings.cache_clear()
    reset_engine()
    init_db()
    with TestClient(app) as client:
        yield client
    reset_engine()
    get_settings.cache_clear()


def test_health_and_capabilities(isolated_client):
    h = isolated_client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["database"] == "ok"

    cap = isolated_client.get("/api/config/capabilities")
    assert cap.status_code == 200
    assert "Startups" in cap.json()["business_categories"]
    assert cap.json()["database_backend"] == "sqlite"


def test_auth_register_login_and_isolated_leads(isolated_client):
    r1 = isolated_client.post(
        "/api/auth/register",
        json={"email": "alice@acme.io", "password": "secret123", "full_name": "Alice"},
    )
    assert r1.status_code == 200
    tok1 = r1.json()["access_token"]
    h1 = {"Authorization": f"Bearer {tok1}"}

    me = isolated_client.get("/api/auth/me", headers=h1)
    assert me.status_code == 200
    assert me.json()["email"] == "alice@acme.io"

    bad = isolated_client.post(
        "/api/auth/login",
        json={"email": "alice@acme.io", "password": "wrongpassword"},
    )
    assert bad.status_code == 401

    # Save lead as Alice
    save_r = isolated_client.post(
        "/api/leads",
        headers=h1,
        json={
            "mode": "business",
            "name": "Sarah Jenkins",
            "designation": "Co-Founder & CEO",
            "organization": "Acme Cloud AI",
            "category": "Startups",
            "email": "sarah@acmecloud.ai",
            "website": "https://acmecloud.ai",
            "location": "San Francisco, CA",
            "source_url": "https://acmecloud.ai/team",
            "confidence": "High",
            "confidence_score": 0.9,
        },
    )
    assert save_r.status_code == 200
    lead_id = save_r.json()["id"]

    # Register second user Bob -> should NOT see Alice's leads
    r2 = isolated_client.post(
        "/api/auth/register",
        json={"email": "bob@other.io", "password": "secret123", "full_name": "Bob"},
    )
    h2 = {"Authorization": f"Bearer {r2.json()['access_token']}"}
    bob_leads = isolated_client.get("/api/leads", headers=h2)
    assert bob_leads.json()["count"] == 0

    # Alice sees her lead and can delete it
    alice_leads = isolated_client.get("/api/leads", headers=h1)
    assert alice_leads.json()["count"] == 1
    assert alice_leads.json()["leads"][0]["email"] == "sarah@acmecloud.ai"

    del_r = isolated_client.delete(f"/api/leads/{lead_id}", headers=h1)
    assert del_r.status_code == 200
    assert isolated_client.get("/api/leads", headers=h1).json()["count"] == 0


def test_business_search_history_jobs_and_excel_export(isolated_client, monkeypatch):
    async def fake_biz_search(req: BusinessSearchRequest, progress_cb=None):
        return [
            BusinessContact(
                full_name="Sarah Jenkins",
                designation="Co-Founder & CEO",
                company_name="Acme Cloud AI",
                business_category="Startups",
                business_email="sarah@acmecloud.ai",
                email_status="verified_public_and_mx",
                email_mx_valid=True,
                email_detail="Live MX",
                profile_url="https://linkedin.com/in/sarah-jenkins",
                company_website="https://acmecloud.ai",
                location="California, United States",
                source_url="https://acmecloud.ai/team",
                source_type="company_website",
                confidence="High",
                confidence_score=0.95,
            )
        ]

    import academic_bot.app as app_module

    monkeypatch.setattr(app_module, "run_business_search", fake_biz_search)

    parsed = isolated_client.post(
        "/api/business/parse",
        json={"prompt": "Find 20 founders of AI startups in California"},
    )
    assert parsed.status_code == 200
    assert parsed.json()["state"] == "California"

    resp = isolated_client.post(
        "/api/business/search",
        json={"industry": "Startups", "subcategory": "AI", "state": "California", "limit": 20},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 1
    assert data["with_email_count"] == 1

    hist = isolated_client.get("/api/history")
    assert hist.status_code == 200
    assert len(hist.json()["items"]) >= 1
    assert hist.json()["items"][0]["mode"] == "business"

    # Excel export returns valid .xlsx workbook
    xlsx_resp = isolated_client.post(
        "/api/export/excel",
        json={"mode": "business", "results": data["results"]},
    )
    assert xlsx_resp.status_code == 200
    wb = load_workbook(io.BytesIO(xlsx_resp.content))
    ws = wb.active
    assert ws["A1"].value == "Full Name"
    assert ws["A2"].value == "Sarah Jenkins"
    assert ws["E2"].value == "sarah@acmecloud.ai"

    # Background job queuing
    job_resp = isolated_client.post(
        "/api/jobs",
        json={"mode": "business", "business_query": {"industry": "Startups", "limit": 10}},
    )
    assert job_resp.status_code == 200
    jid = job_resp.json()["id"]
    detail = isolated_client.get(f"/api/jobs/{jid}")
    assert detail.status_code == 200
    assert detail.json()["id"] == jid


def test_rate_limiter_enforces_limit():
    limiter = SlidingWindowRateLimiter(max_per_minute=2)
    limiter.check("127.0.0.1")
    limiter.check("127.0.0.1")
    with pytest.raises(HTTPException) as exc:
        limiter.check("127.0.0.1")
    assert exc.value.status_code == 429


def test_multipage_routes_prototypes_and_agent_plan(isolated_client):
    for route in (
        "/",
        "/workspace",
        "/how-to-use",
        "/how-to-use/dashboard",
        "/how-to-use/prototypes",
        "/how-to-use/setup",
        "/login",
        "/register",
        "/static/styles.css",
        "/static/app.js",
    ):
        resp = isolated_client.get(route)
        assert resp.status_code == 200, f"Route failed: {route}"

    protos = isolated_client.get("/api/prototypes")
    assert protos.status_code == 200
    assert len(protos.json()["prototypes"]) >= 4

    plan_biz = isolated_client.post(
        "/api/agent/plan",
        json={"prompt": "Find 40 founders of AI startups in California", "preferred_mode": "auto"},
    )
    assert plan_biz.status_code == 200
    assert plan_biz.json()["mode"] == "business"
    assert plan_biz.json()["query"]["state"] == "California"

    plan_acad = isolated_client.post(
        "/api/agent/plan",
        json={"prompt": "Find PhD students working on robotics at MIT", "preferred_mode": "auto"},
    )
    assert plan_acad.status_code == 200
    assert plan_acad.json()["mode"] == "academic"
    assert plan_acad.json()["query"]["institution"] == "MIT"


def test_production_auth_gate_blocks_unauthenticated_workspace_apis(tmp_path, monkeypatch):
    db_file = tmp_path / "prod_gate.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-prod-secret")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.delenv("AUTH_REQUIRED", raising=False)
    get_settings.cache_clear()
    reset_engine()
    init_db()

    with TestClient(app) as client:
        cap = client.get("/api/config/capabilities")
        assert cap.status_code == 200
        assert cap.json()["auth_required"] is True

        # Unauthenticated access to workspace APIs is blocked with 401
        assert client.post("/api/agent/plan", json={"prompt": "robotics at MIT"}).status_code == 401
        assert client.post("/api/search", json={"research_field": "robotics"}).status_code == 401
        assert client.post("/api/business/search", json={"industry": "Startups"}).status_code == 401
        assert client.post("/api/verify-email", json={"email": "test@mit.edu"}).status_code == 401
        assert client.get("/api/leads").status_code == 401
        assert client.get("/api/history").status_code == 401
        assert client.post("/api/export/excel", json={"mode": "business", "results": []}).status_code == 401

        # Public routes and prototypes stay accessible
        assert client.get("/").status_code == 200
        assert client.get("/how-to-use/prototypes").status_code == 200
        assert client.get("/api/prototypes").status_code == 200

        # Registering unlocks authenticated access
        reg = client.post(
            "/api/auth/register",
            json={"email": "founder@company.io", "password": "password123", "full_name": "Founder"},
        )
        assert reg.status_code == 200
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        assert client.post("/api/agent/plan", headers=headers, json={"prompt": "AI founders in California"}).status_code == 200
        assert client.get("/api/leads", headers=headers).status_code == 200

    reset_engine()
    get_settings.cache_clear()
