import pytest

from academic_bot.business.models import BUSINESS_CATEGORIES, BusinessContact, BusinessSearchRequest
from academic_bot.business.query_parser import parse_business_query
from academic_bot.business.sources.company_crawler import parse_company_team_page
from academic_bot.business.engine import compute_confidence, deduplicate_business_contacts


def test_parse_business_natural_query_california_ai_founders():
    req = parse_business_query(
        "Find 100 founders of AI startups in California with publicly available business emails."
    )
    assert req.limit == 100
    assert "founder" in req.job_title.lower()
    assert req.industry == "Startups"
    assert "ai" in (req.subcategory + " " + req.keywords).lower()
    assert req.state == "California"
    assert req.country == "United States"
    assert req.only_with_email is True


def test_parse_business_natural_query_europe_saas_cto():
    req = parse_business_query(
        "Find 40 CTOs at SaaS companies in Berlin, Germany"
    )
    assert req.limit == 40
    assert "cto" in req.job_title.lower()
    assert req.industry == "SaaS and Technology"
    assert req.city == "Berlin"
    assert req.country == "Germany"


def test_parse_company_team_page_extracts_leadership_emails_profiles_and_blanks():
    html = """
    <html>
      <head><title>Leadership Team | Acme Cloud AI</title></head>
      <body>
        <h1>Our Leadership</h1>
        <div class="team-card">
          <h3>Sarah Jenkins</h3>
          <p class="title">Co-Founder & CEO</p>
          <a href="mailto:sarah@acmecloud.ai">sarah@acmecloud.ai</a>
          <a href="https://www.linkedin.com/in/sarah-jenkins-ai">LinkedIn</a>
        </div>
        <div class="team-card">
          <h3>David Park</h3>
          <p class="title">Chief Technology Officer</p>
          <a href="https://github.com/dpark-dev">GitHub</a>
          <!-- No public email listed for David -->
        </div>
        <div class="team-card">
          <h3>Elena Meyer</h3>
          <p class="title">VP of Marketing</p>
          <p>Reach me: elena.meyer [at] acmecloud [dot] ai</p>
        </div>
      </body>
    </html>
    """
    contacts = parse_company_team_page(
        html=html,
        page_url="https://acmecloud.ai/team",
        company_name="Acme Cloud AI",
        company_website="https://acmecloud.ai",
        business_category="SaaS and Technology",
        location="San Francisco, California, United States",
    )
    by_name = {c.full_name: c for c in contacts}
    assert "Sarah Jenkins" in by_name
    assert by_name["Sarah Jenkins"].business_email == "sarah@acmecloud.ai"
    assert "linkedin.com/in/sarah-jenkins-ai" in by_name["Sarah Jenkins"].profile_url
    assert "CEO" in by_name["Sarah Jenkins"].designation

    assert "David Park" in by_name
    assert by_name["David Park"].business_email == ""
    assert "github.com/dpark-dev" in by_name["David Park"].profile_url

    assert "Elena Meyer" in by_name
    assert by_name["Elena Meyer"].business_email == "elena.meyer@acmecloud.ai"


def test_confidence_and_deduplication():
    c1 = BusinessContact(
        full_name="Sarah Jenkins",
        designation="Co-Founder & CEO",
        company_name="Acme Cloud AI",
        business_category="SaaS and Technology",
        business_email="",
        company_website="https://acmecloud.ai",
        source_url="https://acmecloud.ai/about",
    )
    c2 = BusinessContact(
        full_name="Sarah Jenkins",
        designation="Co-Founder & CEO",
        company_name="Acme Cloud AI Inc.",
        business_category="SaaS and Technology",
        business_email="sarah@acmecloud.ai",
        email_mx_valid=True,
        profile_url="https://www.linkedin.com/in/sarah-jenkins-ai",
        company_website="https://acmecloud.ai",
        source_url="https://acmecloud.ai/team",
    )
    merged = deduplicate_business_contacts([c1, c2])
    assert len(merged) == 1
    assert merged[0].business_email == "sarah@acmecloud.ai"
    label, score = compute_confidence(merged[0])
    assert label == "High"
    assert score >= 0.8
