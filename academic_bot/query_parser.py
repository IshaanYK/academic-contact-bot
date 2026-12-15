from __future__ import annotations

import re

from academic_bot.geo import COUNTRY_ALIASES, COUNTRY_NAME_BY_CODE, EU27_CODES
from academic_bot.models import ALL_ROLES, SearchRequest

ROLE_TRIGGERS: list[tuple[str, list[str]]] = [
    ("PhD Student", ["phd student", "phd students", "phd candidate", "doctoral", "ph.d."]),
    ("PhD Graduate in Academia", ["postdoc", "postdocs", "postdoctoral", "professor", "faculty", "phd graduate", "phd graduates", "lecturer"]),
    ("Research Scholar", ["research scholar", "research scholars", "visiting scholar", "research fellow", "research fellows"]),
]

FULL_NAME_ALIASES: dict[str, list[str]] = {
    k: v for k, v in COUNTRY_ALIASES.items() if len(k) > 2
}
UPPERCASE_SHORT_CODES: dict[str, list[str]] = {
    k.upper(): v for k, v in COUNTRY_ALIASES.items() if len(k) == 2
}


def parse_natural_query(prompt: str) -> SearchRequest:
    """Parse a conversational bot prompt into structured search parameters."""
    text = (prompt or "").strip()
    lower = text.lower()

    roles: list[str] = []
    for role_cat, triggers in ROLE_TRIGGERS:
        if any(t in lower for t in triggers):
            roles.append(role_cat)
    if not roles:
        roles = list(ALL_ROLES)

    found_countries: list[str] = []
    for alias in sorted(FULL_NAME_ALIASES.keys(), key=len, reverse=True):
        if alias in ("all", "all (us + eu)", "us + eu"):
            continue
        if re.search(rf"\b{re.escape(alias)}\b", lower):
            for code in FULL_NAME_ALIASES[alias]:
                if code not in found_countries:
                    found_countries.append(code)

    # Match 2-letter ISO/EU codes ONLY when written in UPPERCASE
    for short_code, codes in UPPERCASE_SHORT_CODES.items():
        if re.search(rf"\b{re.escape(short_code)}\b", text):
            for code in codes:
                if code not in found_countries:
                    found_countries.append(code)

    if not found_countries:
        country_str = "All (US + EU)"
    elif len(found_countries) == 1:
        country_str = COUNTRY_NAME_BY_CODE.get(found_countries[0], found_countries[0])
    elif set(found_countries) == EU27_CODES:
        country_str = "European Union"
    else:
        country_str = ",".join(found_countries)

    institution = ""
    at_match = re.search(
        r"\bat\s+([A-Z][A-Za-z0-9&.\-\s]{1,55}?)(?=\s+(?:in|on|about|working|studying|for)\b|$)",
        text,
    )
    if at_match:
        institution = at_match.group(1).strip(" ,.")

    field = text
    strip_patterns = [
        r"^(?:find|search|get|show|give\s+me|locate|list)\s+",
        r"\b(?:phd\s+students?|phd\s+candidates?|doctoral\s+(?:students?|researchers?)|phd\s+graduates?(?:\s+in\s+academia)?|postdocs?|postdoctoral\s+(?:researchers?|fellows?)|research\s+scholars?|professors?|researchers?|people|contacts?|emails?)\b",
        r"\b(?:who\s+work\s+in\s+academia|working\s+on|researching|studying|focusing\s+on|specializing\s+in|about|in\s+the\s+field\s+of|in\s+us\s+and\s+eu|across\s+us\s+and\s+eu)\b",
    ]
    for pat in strip_patterns:
        field = re.sub(pat, " ", field, flags=re.IGNORECASE)
    if institution:
        field = re.sub(rf"\b(?:at\s+)?{re.escape(institution)}\b", " ", field, flags=re.IGNORECASE)
    for alias in sorted(FULL_NAME_ALIASES.keys(), key=len, reverse=True):
        field = re.sub(rf"\b(?:in|from|at)?\s*{re.escape(alias)}\b", " ", field, flags=re.IGNORECASE)
    for short_code in UPPERCASE_SHORT_CODES:
        field = re.sub(rf"\b(?:in|from|at)?\s*{re.escape(short_code)}\b", " ", field)
    field = re.sub(r"\b(?:and|or|at|in|on|for|of|with|the|a|an|to)\b", " ", field, flags=re.IGNORECASE)
    field = re.sub(r"\s+", " ", field).strip(" ,.?!;:")

    if not field:
        field = text

    return SearchRequest(
        research_field=field,
        country=country_str,
        institution=institution,
        roles=roles,
    )
