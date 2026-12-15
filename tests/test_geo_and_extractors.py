import pytest

from academic_bot.geo import (
    EU27_CODES,
    email_matches_target_country,
    is_us_or_eu_country,
    normalize_country_filter,
    url_matches_us_or_eu,
)
from academic_bot.extractors import (
    classify_role,
    extract_academic_emails,
    parse_academic_page,
)


def test_eu27_and_us_normalization():
    assert len(EU27_CODES) == 27
    assert "US" not in EU27_CODES
    assert "GB" not in EU27_CODES
    assert "CH" not in EU27_CODES

    assert normalize_country_filter("United States") == ["US"]
    assert normalize_country_filter("usa") == ["US"]
    assert normalize_country_filter("Germany") == ["DE"]
    assert normalize_country_filter("Netherlands") == ["NL"]
    assert normalize_country_filter("European Union") == sorted(EU27_CODES)
    assert normalize_country_filter("EU") == sorted(EU27_CODES)
    assert is_us_or_eu_country("FR") is True
    assert is_us_or_eu_country("GB") is False
    assert is_us_or_eu_country("IN") is False


def test_url_matches_us_or_eu():
    assert url_matches_us_or_eu("https://www.csail.mit.edu/people") is True
    assert url_matches_us_or_eu("https://www.inria.fr/en/team") is True
    assert url_matches_us_or_eu("https://www.tu-berlin.de/en/robotics") is True
    assert url_matches_us_or_eu("https://www.ox.ac.uk/people") is False
    assert url_matches_us_or_eu("https://www.utoronto.ca/faculty") is False
    assert email_matches_target_country("wang@lzu.edu.cn", ["US"]) is False
    assert email_matches_target_country("alice@ox.ac.uk", ["DE", "FR"]) is False
    assert email_matches_target_country("wesg@mit.edu", ["US"]) is True


def test_extract_academic_emails_handles_mailto_plaintext_and_obfuscated():
    html = """
    <html><body>
      <p>Contact: <a href="mailto:j.doe@mit.edu?subject=Hi">Email me</a></p>
      <p>Authors: {alice.chen, b.miller}@cs.stanford.edu</p>
      <p>Dr. Weber: weber [at] informatik.tu-muenchen [dot] de</p>
      <p>Ignore generic: info@mit.edu, webmaster@tu-muenchen.de, personal@gmail.com</p>
      <img src="avatar@2x.png" />
    </body></html>
    """
    emails = extract_academic_emails(html)
    assert "j.doe@mit.edu" in emails
    assert "alice.chen@cs.stanford.edu" in emails
    assert "b.miller@cs.stanford.edu" in emails
    assert "weber@informatik.tu-muenchen.de" in emails
    assert "info@mit.edu" not in emails
    assert "webmaster@tu-muenchen.de" not in emails
    assert "personal@gmail.com" not in emails
    assert "avatar@2x.png" not in emails


def test_classify_role_categories():
    assert classify_role("PhD Student in Machine Learning")[0] == "PhD Student"
    assert classify_role("Doctoral Researcher (Doktorand)")[0] == "PhD Student"
    assert classify_role("Postdoctoral Researcher")[0] == "PhD Graduate in Academia"
    assert classify_role("Assistant Professor of Robotics")[0] == "PhD Graduate in Academia"
    assert classify_role("Visiting Research Scholar")[0] == "Research Scholar"
    assert classify_role("Research Fellow")[0] == "Research Scholar"


def test_parse_academic_directory_page_preserves_per_person_email_and_blank_when_missing():
    html = """
    <html>
      <head><title>People | Vision Lab - Stanford University</title></head>
      <body>
        <h1>Vision Lab Members</h1>
        <h2>PhD Students</h2>
        <div class="person-card">
          <h3>Alice Chen</h3>
          <p class="role">PhD Candidate</p>
          <p class="topic">3D Computer Vision and Neural Rendering</p>
          <a href="mailto:alice.chen@stanford.edu">alice.chen@stanford.edu</a>
        </div>
        <div class="person-card">
          <h3>Bob Miller</h3>
          <p class="topic">Self-supervised Video Learning</p>
          <!-- No email listed for Bob -->
        </div>
        <h2>Postdoctoral Researchers</h2>
        <div class="person-card">
          <h3>Dr. Clara Rossi</h3>
          <p class="role">Postdoctoral Fellow</p>
          <p class="topic">Embodied AI and Robotics</p>
          <p>Email: clara.rossi [at] stanford [dot] edu</p>
        </div>
      </body>
    </html>
    """
    contacts = parse_academic_page(
        html=html,
        page_url="https://vision.stanford.edu/people",
        default_institution="Stanford University",
        default_country="United States",
        research_field_hint="Computer Vision",
    )
    by_name = {c.name: c for c in contacts}
    assert "Alice Chen" in by_name
    assert by_name["Alice Chen"].email == "alice.chen@stanford.edu"
    assert by_name["Alice Chen"].role_category == "PhD Student"
    assert by_name["Alice Chen"].source_url == "https://vision.stanford.edu/people"

    assert "Bob Miller" in by_name
    assert by_name["Bob Miller"].email == ""
    assert by_name["Bob Miller"].role_category == "PhD Student"

    assert "Clara Rossi" in by_name or "Dr. Clara Rossi" in by_name
    clara = by_name.get("Dr. Clara Rossi") or by_name["Clara Rossi"]
    assert clara.email == "clara.rossi@stanford.edu"
    assert clara.role_category == "PhD Graduate in Academia"


def test_parse_single_researcher_homepage_without_email_leaves_blank():
    html = """
    <html>
      <head><title>Jonas Weber - PhD Student - TU Berlin</title></head>
      <body>
        <h1>Jonas Weber</h1>
        <p>I am a PhD student in the Machine Learning Group at TU Berlin.</p>
        <p>Research interests: Graph Neural Networks and Causal Inference.</p>
      </body>
    </html>
    """
    contacts = parse_academic_page(
        html=html,
        page_url="https://ml.tu-berlin.de/~jweber/",
        default_institution="TU Berlin",
        default_country="Germany",
        research_field_hint="Machine Learning",
    )
    assert len(contacts) == 1
    c = contacts[0]
    assert c.name == "Jonas Weber"
    assert c.role_category == "PhD Student"
    assert c.institution == "TU Berlin"
    assert c.email == ""
    assert c.source_url == "https://ml.tu-berlin.de/~jweber/"
