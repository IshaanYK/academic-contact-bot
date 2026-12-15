from fastapi.testclient import TestClient
import pytest

from academic_bot.app import app
from academic_bot.cli import _find_available_port
from academic_bot.models import ResearcherContact, SearchRequest
from academic_bot.query_parser import parse_natural_query
from academic_bot.sources.openalex import expand_institution_queries


def test_find_available_port_returns_open_port():
    port = _find_available_port("127.0.0.1", 18765)
    assert isinstance(port, int)
    assert port >= 18765


def test_expand_institution_queries_handles_eu_and_us_abbreviations():
    assert "Technical University of Munich" in expand_institution_queries("TU Munich")
    assert "Massachusetts Institute of Technology" in expand_institution_queries("MIT")
    assert "Technical University of Dresden" in expand_institution_queries("TU Dresden")


def test_parse_natural_query_extracts_field_country_institution_roles():
    q = parse_natural_query(
        "Find PhD students and research scholars working on quantum error correction at MIT in Germany and US"
    )
    assert "quantum error correction" in q.research_field.lower()
    assert q.institution == "MIT"
    assert "PhD Student" in q.roles
    assert "Research Scholar" in q.roles

    # Ensure lowercase "at" does not collide with Austria ("AT")
    q2 = parse_natural_query("give me emails of PhD students working on robotics at MIT")
    assert q2.institution == "MIT"
    assert q2.country == "All (US + EU)"
    assert q2.research_field.lower() == "robotics"

    q3 = parse_natural_query("Find PhD students in AI in the US")
    assert q3.country == "United States"
    assert q3.research_field.lower() == "ai"


def test_api_search_and_csv_export(monkeypatch):
    async def fake_run_search(req: SearchRequest, progress_cb=None):
        return [
            ResearcherContact(
                name="Elena Conti",
                current_role="PhD Student",
                role_category="PhD Student",
                institution="Politecnico di Milano",
                country="Italy",
                research_area="Federated Learning",
                email="elena.conti@polimi.it",
                source_url="https://deib.polimi.it/people/elena-conti",
                source_type="university_page",
            ),
            ResearcherContact(
                name="Marcus Reed",
                current_role="Research Scholar",
                role_category="Research Scholar",
                institution="MIT",
                country="United States",
                research_area="Federated Learning",
                email="",
                source_url="https://csail.mit.edu/person/marcus-reed",
                source_type="university_page",
            ),
        ]

    import academic_bot.app as app_module

    monkeypatch.setattr(app_module, "run_search", fake_run_search)
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Academic" in home.text

    resp = client.post(
        "/api/search",
        json={
            "research_field": "Federated Learning",
            "country": "All (US + EU)",
            "institution": "",
            "roles": ["PhD Student", "PhD Graduate in Academia", "Research Scholar"],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["count"] == 2
    assert data["with_email_count"] == 1
    assert data["results"][0]["email"] == "elena.conti@polimi.it"
    assert data["results"][1]["email"] == ""

    csv_resp = client.post(
        "/api/export/csv",
        json={"results": data["results"]},
    )
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "elena.conti@polimi.it" in csv_resp.text
    assert "Marcus Reed" in csv_resp.text
