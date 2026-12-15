from __future__ import annotations

import html as html_lib
import re
import unicodedata
from urllib.parse import urlparse

from bs4 import BeautifulSoup, Tag

from academic_bot.geo import infer_country_from_host
from academic_bot.models import ResearcherContact

EMAIL_RE = re.compile(
    r"\b[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,15}\b"
)
GROUPED_EMAIL_RE = re.compile(
    r"[\{\(\[]\s*([a-zA-Z0-9._%+\-]+(?:\s*[,;/]\s*[a-zA-Z0-9._%+\-]+)+)\s*[\}\)\]]\s*@\s*([a-zA-Z0-9.\-]+\.[a-zA-Z]{2,15})"
)
OBFUSCATED_EMAIL_RE = re.compile(
    r"\b([a-zA-Z0-9._%+\-]+)\s*(?:\[at\]|\(at\)|\{at\}|<at>|\s+at\s+)\s*"
    r"([a-zA-Z0-9.\-]+(?:\s*(?:\[dot\]|\(dot\)|\{dot\}|<dot>|\s+dot\s+|\.)\s*[a-zA-Z0-9\-]+)+)\b",
    re.IGNORECASE,
)

GENERIC_LOCAL_PARTS = {
    "info",
    "contact",
    "admin",
    "support",
    "webmaster",
    "postmaster",
    "noreply",
    "no-reply",
    "donotreply",
    "admissions",
    "office",
    "help",
    "helpdesk",
    "press",
    "media",
    "privacy",
    "security",
    "jobs",
    "careers",
    "hr",
    "legal",
    "feedback",
    "sales",
    "marketing",
    "communications",
    "web",
    "www",
    "editor",
    "editorial",
    "subscribe",
    "unsubscribe",
    "newsletter",
    "events",
    "accessibility",
    "abuse",
}

FREE_WEBMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.uk",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "msn.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "protonmail.com",
    "proton.me",
    "pm.me",
    "gmx.com",
    "gmx.de",
    "web.de",
    "mail.com",
    "yandex.com",
    "qq.com",
    "163.com",
    "example.com",
    "example.org",
    "domain.com",
    "sentry.io",
    "wixpress.com",
}

BAD_EMAIL_TLDS = {
    "png",
    "jpg",
    "jpeg",
    "gif",
    "svg",
    "webp",
    "css",
    "js",
    "pdf",
    "woff",
    "woff2",
    "ico",
}

ROLE_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "PhD Student",
        "PhD Student",
        re.compile(
            r"\b(?:ph\.?\s*d\.?\s*(?:students?|candidates?|researchers?|fellows?)|"
            r"doctoral\s+(?:students?|candidates?|researchers?|fellows?)|"
            r"predoctoral\s+(?:researchers?|fellows?)|"
            r"doktorand(?:en|in|innen)?|doctorant(?:e|s|es)?|dottorand[oi]|promovend(?:us|i)|"
            r"graduate\s+research\s+assistants?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Research Scholar",
        "Research Scholar",
        re.compile(
            r"\b(?:visiting\s+(?:research\s+)?scholars?|research\s+scholars?|"
            r"visiting\s+researchers?|research\s+fellows?|research\s+associates?|"
            r"wissenschaftliche[rn]?\s+mitarbeiter(?:in|innen)?|charg[eé]s?\s+de\s+recherche|"
            r"investigador(?:a|es|as)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "PhD Graduate in Academia",
        "Postdoctoral Researcher",
        re.compile(
            r"\b(?:postdoctoral\s+(?:researchers?|fellows?|scholars?|associates?)|"
            r"post[\s\-]?doc(?:toral)?s?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "PhD Graduate in Academia",
        "Professor / Academic Faculty",
        re.compile(
            r"\b(?:assistant\s+professors?|associate\s+professors?|full\s+professors?|"
            r"professors?|senior\s+lecturers?|lecturers?|principal\s+investigators?|"
            r"research\s+scientists?|group\s+leaders?|ma[iî]tres?\s+de\s+conf[eé]rences|"
            r"privatdozent(?:en)?|universit[aä]tsprofessoren?|faculty\s+members?)\b",
            re.IGNORECASE,
        ),
    ),
]

PERSON_NAME_RE = re.compile(
    r"^(?:(?:Prof\.|Dr\.|Ir\.|Dipl\.-Ing\.)\s+)?"
    r"[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'\-]+"
    r"(?:\s+(?:van|von|de|del|della|la|di|el|al|[A-Z]\.?|[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ'\-]+)){1,4}$"
)


def is_valid_academic_email(email: str) -> bool:
    if not email or "@" not in email:
        return False
    cleaned = email.strip().lower()
    if not EMAIL_RE.fullmatch(cleaned):
        return False
    local, domain = cleaned.split("@", 1)
    tld = domain.rsplit(".", 1)[-1]
    if tld in BAD_EMAIL_TLDS or len(tld) < 2:
        return False
    if local in GENERIC_LOCAL_PARTS:
        return False
    if any(local.startswith(prefix) for prefix in ("noreply", "no-reply", "donotreply")):
        return False
    if domain in FREE_WEBMAIL_DOMAINS:
        return False
    return True


def extract_academic_emails(text_or_html: str) -> list[str]:
    """Extract only publicly listed academic/institutional emails from HTML or text."""
    if not text_or_html:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        c = candidate.strip().strip(".,;:)>]\"'").lower()
        if c not in seen and is_valid_academic_email(c):
            seen.add(c)
            found.append(c)

    # 1. Explicit mailto links first
    if "<" in text_or_html and "mailto:" in text_or_html.lower():
        soup = BeautifulSoup(text_or_html, "lxml")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                addr = href[7:].split("?", 1)[0].strip()
                _add(html_lib.unescape(addr))
        visible_text = soup.get_text(" ", strip=True)
    else:
        visible_text = html_lib.unescape(text_or_html)

    decoded = html_lib.unescape(visible_text)

    # 2. Grouped emails like `{alice, bob, charlie}@cs.stanford.edu` (common on arXiv/ML papers)
    for locals_blob, domain in GROUPED_EMAIL_RE.findall(decoded):
        for part in re.split(r"[,;/]", locals_blob):
            loc = part.strip()
            if loc:
                _add(f"{loc}@{domain}")

    # 3. Plaintext emails
    for match in EMAIL_RE.findall(decoded):
        _add(match)

    # 4. Literally written academic obfuscations like `name [at] uni [dot] edu`
    for local, dom_part in OBFUSCATED_EMAIL_RE.findall(decoded):
        norm_dom = re.sub(
            r"\s*(?:\[dot\]|\(dot\)|\{dot\}|<dot>|\s+dot\s+)\s*",
            ".",
            dom_part,
            flags=re.IGNORECASE,
        )
        norm_dom = re.sub(r"\s+", "", norm_dom)
        _add(f"{local}@{norm_dom}")

    return found


def classify_role(text: str) -> tuple[str, str]:
    """Return (role_category, specific_role_label) or ('', '') if none matched."""
    if not text:
        return "", ""
    for category, default_label, pattern in ROLE_PATTERNS:
        m = pattern.search(text)
        if m:
            matched_phrase = re.sub(r"\s+", " ", m.group(0)).strip()
            # Normalize capitalization cleanly while preserving acronyms like PhD
            if "phd" in matched_phrase.lower() or "ph.d" in matched_phrase.lower():
                if "candidate" in matched_phrase.lower():
                    return category, "PhD Candidate"
                if "fellow" in matched_phrase.lower():
                    return category, "PhD Fellow"
                return category, "PhD Student"
            return category, matched_phrase.title() if matched_phrase.islower() else matched_phrase
    return "", ""


def _ascii_tokens(name: str) -> list[str]:
    norm = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"\b(?:prof|dr|ir|mr|ms|mrs)\b\.?", "", norm, flags=re.IGNORECASE)
    return [t.lower() for t in re.findall(r"[A-Za-z]{2,}", cleaned)]


def match_email_to_author(author_name: str, emails: list[str], total_authors: int = 2) -> str:
    """Safely associate a public email with an author only when unambiguous."""
    if not emails:
        return ""
    if total_authors == 1 and len(emails) == 1:
        return emails[0]
    tokens = _ascii_tokens(author_name)
    if not tokens:
        return ""
    surname = tokens[-1]
    first = tokens[0]
    candidates: list[str] = []
    for email in emails:
        local = email.split("@", 1)[0].lower()
        local_alpha = re.sub(r"[^a-z]", "", local)
        if len(surname) >= 3 and surname in local_alpha:
            candidates.append(email)
        elif len(first) >= 3 and len(surname) >= 2 and (first + surname[0]) in local_alpha:
            candidates.append(email)
        elif len(first) >= 2 and len(surname) >= 3 and (first[0] + surname) in local_alpha:
            candidates.append(email)
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        # Prefer one containing full first + surname
        for c in candidates:
            la = re.sub(r"[^a-z]", "", c.split("@", 1)[0].lower())
            if first in la and surname in la:
                return c
        return candidates[0]
    return ""


def _clean_name(raw: str) -> str:
    txt = re.sub(r"\s+", " ", raw).strip(" |·-–—:,")
    txt = re.sub(r"\s*\([^)]*\)\s*$", "", txt).strip()
    return txt


def _looks_like_person_name(text: str) -> bool:
    if not text or len(text) < 4 or len(text) > 65:
        return False
    lower = text.lower()
    banned_words = {
        "phd", "student", "students", "postdoc", "postdoctoral", "research",
        "faculty", "members", "people", "team", "university", "department",
        "institute", "laboratory", "lab", "group", "contact", "email",
        "publications", "projects", "about", "home", "news", "alumni",
        "scholars", "staff", "directory", "welcome", "curriculum", "vitae",
    }
    words = [w.strip(".,").lower() for w in text.split()]
    if len(words) < 2 or len(words) > 5:
        return False
    if any(w in banned_words for w in words):
        return False
    return bool(PERSON_NAME_RE.match(text))


def _extract_research_snippet(text: str, fallback: str) -> str:
    m = re.search(
        r"(?:research\s+(?:interests?|areas?|topics?|focus)|interests?|working\s+on)\s*[:\-]\s*([^\n.;]{4,140})",
        text,
        re.IGNORECASE,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()
    return fallback


def _extract_card_contacts(
    soup: BeautifulSoup,
    page_url: str,
    institution: str,
    country: str,
    research_field_hint: str,
) -> list[ResearcherContact]:
    results: list[ResearcherContact] = []
    seen_names: set[str] = set()
    active_section_role = ("", "")

    # Walk headings and candidate person containers in document order
    for el in soup.find_all(["h1", "h2", "h3", "h4", "div", "li", "tr", "article"]):
        if not isinstance(el, Tag):
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            heading_txt = el.get_text(" ", strip=True)
            if len(heading_txt) < 80:
                cat, lbl = classify_role(heading_txt)
                if cat:
                    active_section_role = (cat, lbl)
            continue

        # Only inspect leaf-ish person containers (avoid giant wrapper divs)
        text = el.get_text(" ", strip=True)
        if not text or len(text) > 900 or len(text) < 6:
            continue
        # Skip if container itself holds multiple sub-cards of the same kind
        nested_cards = el.find_all(["h3", "h4", "strong", "b"], limit=6)
        name_candidate = ""
        for tag in nested_cards:
            cand = _clean_name(tag.get_text(" ", strip=True))
            if _looks_like_person_name(cand):
                name_candidate = cand
                break
        if not name_candidate and el.name in ("li", "tr"):
            first_chunk = _clean_name(re.split(r"[,|\-–—\n]", text, maxsplit=1)[0])
            if _looks_like_person_name(first_chunk):
                name_candidate = first_chunk
        if not name_candidate:
            continue

        # Avoid counting outer wrapper if a child div/li already captures this exact person
        if el.name == "div" and el.find(["div", "li", "article"], class_=re.compile(r"person|member|card|profile|people", re.I)):
            continue

        norm_name = name_candidate.lower()
        if norm_name in seen_names:
            continue

        cat, lbl = classify_role(text)
        if not cat:
            cat, lbl = active_section_role
        if not cat:
            continue

        emails = extract_academic_emails(str(el))
        email = ""
        if len(emails) == 1:
            email = emails[0]
        elif len(emails) > 1:
            email = match_email_to_author(name_candidate, emails, total_authors=2)

        topic = _extract_research_snippet(text, "")
        if not topic:
            # Try explicit topic/bio element inside card
            for sub in el.find_all(["p", "span", "div"], class_=re.compile(r"topic|interest|research|bio|area|desc", re.I)):
                t = sub.get_text(" ", strip=True)
                if 4 <= len(t) <= 140 and t != name_candidate:
                    topic = t
                    break
        if not topic:
            topic = research_field_hint

        seen_names.add(norm_name)
        results.append(
            ResearcherContact(
                name=name_candidate,
                current_role=lbl,
                role_category=cat,
                institution=institution,
                country=country,
                research_area=topic,
                email=email,
                source_url=page_url,
                source_type="university_page",
            )
        )
    return results


def parse_academic_page(
    html: str,
    page_url: str,
    default_institution: str = "",
    default_country: str = "",
    research_field_hint: str = "",
) -> list[ResearcherContact]:
    """Parse either a multi-person lab/department page or a single researcher homepage."""
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    host = (urlparse(page_url).hostname or "").lower()
    country = default_country or infer_country_from_host(host)
    title_text = soup.title.get_text(" ", strip=True) if soup.title else ""
    institution = default_institution or host

    # Strategy 1: Multi-person directory/lab page
    cards = _extract_card_contacts(
        soup=soup,
        page_url=page_url,
        institution=institution,
        country=country,
        research_field_hint=research_field_hint,
    )
    if len(cards) >= 2:
        return cards

    # Strategy 2: Single-person academic homepage / profile
    page_text = soup.get_text(" ", strip=True)
    h1 = soup.find("h1")
    h1_text = _clean_name(h1.get_text(" ", strip=True)) if h1 else ""

    person_name = ""
    if _looks_like_person_name(h1_text):
        person_name = h1_text
    else:
        for chunk in re.split(r"[\|\-–—·]", title_text):
            c = _clean_name(chunk)
            if _looks_like_person_name(c):
                person_name = c
                break

    if not person_name:
        return cards

    cat, lbl = classify_role(f"{title_text} {page_text[:2500]}")
    if not cat:
        return cards

    emails = extract_academic_emails(html)
    email = ""
    if len(emails) == 1:
        email = emails[0]
    elif len(emails) > 1:
        email = match_email_to_author(person_name, emails, total_authors=2)

    topic = _extract_research_snippet(page_text[:3000], research_field_hint)
    return [
        ResearcherContact(
            name=person_name,
            current_role=lbl,
            role_category=cat,
            institution=institution,
            country=country,
            research_area=topic,
            email=email,
            source_url=page_url,
            source_type="university_page",
        )
    ]
