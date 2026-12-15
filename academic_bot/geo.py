from __future__ import annotations

from urllib.parse import urlparse

US_CODE = "US"

EU27_COUNTRIES: dict[str, str] = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "HR": "Croatia",
    "CY": "Cyprus",
    "CZ": "Czechia",
    "DK": "Denmark",
    "EE": "Estonia",
    "FI": "Finland",
    "FR": "France",
    "DE": "Germany",
    "GR": "Greece",
    "HU": "Hungary",
    "IE": "Ireland",
    "IT": "Italy",
    "LV": "Latvia",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "MT": "Malta",
    "NL": "Netherlands",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SK": "Slovakia",
    "SI": "Slovenia",
    "ES": "Spain",
    "SE": "Sweden",
}

EU27_CODES: set[str] = set(EU27_COUNTRIES.keys())
ALLOWED_COUNTRY_CODES: set[str] = {US_CODE} | EU27_CODES

COUNTRY_NAME_BY_CODE: dict[str, str] = {
    "US": "United States",
    **EU27_COUNTRIES,
}

COUNTRY_ALIASES: dict[str, list[str]] = {
    "us": ["US"],
    "usa": ["US"],
    "u.s.": ["US"],
    "u.s.a.": ["US"],
    "united states": ["US"],
    "united states of america": ["US"],
    "america": ["US"],
    "eu": sorted(EU27_CODES),
    "europe": sorted(EU27_CODES),
    "european union": sorted(EU27_CODES),
    "eu27": sorted(EU27_CODES),
    "all": sorted(ALLOWED_COUNTRY_CODES),
    "all (us + eu)": sorted(ALLOWED_COUNTRY_CODES),
    "us + eu": sorted(ALLOWED_COUNTRY_CODES),
    "czech republic": ["CZ"],
    "the netherlands": ["NL"],
    "holland": ["NL"],
}

for code, name in COUNTRY_NAME_BY_CODE.items():
    COUNTRY_ALIASES[code.lower()] = [code]
    COUNTRY_ALIASES[name.lower()] = [code]

COUNTRY_TLD_MAP: dict[str, list[str]] = {
    "US": [".edu"],
    "AT": [".ac.at", ".at"],
    "BE": [".be"],
    "BG": [".bg"],
    "HR": [".hr"],
    "CY": [".ac.cy", ".cy"],
    "CZ": [".cz"],
    "DK": [".dk"],
    "EE": [".ee"],
    "FI": [".fi"],
    "FR": [".fr"],
    "DE": [".de"],
    "GR": [".gr"],
    "HU": [".hu"],
    "IE": [".ie"],
    "IT": [".it"],
    "LV": [".lv"],
    "LT": [".lt"],
    "LU": [".lu"],
    "MT": [".edu.mt", ".mt"],
    "NL": [".nl"],
    "PL": [".edu.pl", ".pl"],
    "PT": [".pt"],
    "RO": [".ro"],
    "SK": [".sk"],
    "SI": [".si"],
    "ES": [".es"],
    "SE": [".se"],
}

NON_TARGET_TLDS: tuple[str, ...] = (
    ".ac.uk",
    ".edu.au",
    ".edu.cn",
    ".ac.jp",
    ".ac.in",
    ".edu.sg",
    ".ca",
    ".ch",
    ".uk",
    ".au",
    ".cn",
    ".jp",
    ".in",
    ".ru",
    ".br",
    ".kr",
)


def is_us_or_eu_country(country_code: str | None) -> bool:
    if not country_code:
        return False
    return country_code.strip().upper() in ALLOWED_COUNTRY_CODES


def country_name_from_code(country_code: str | None) -> str:
    if not country_code:
        return ""
    return COUNTRY_NAME_BY_CODE.get(country_code.strip().upper(), "")


def normalize_country_filter(country_input: str | None) -> list[str]:
    if not country_input or not country_input.strip():
        return sorted(ALLOWED_COUNTRY_CODES)
    raw = country_input.strip().lower()
    if raw in COUNTRY_ALIASES:
        return list(COUNTRY_ALIASES[raw])
    # Handle comma/slash separated countries e.g. "Germany, France"
    parts = [p.strip() for p in raw.replace("/", ",").split(",") if p.strip()]
    resolved: list[str] = []
    for part in parts:
        if part in COUNTRY_ALIASES:
            for c in COUNTRY_ALIASES[part]:
                if c not in resolved:
                    resolved.append(c)
    return resolved if resolved else sorted(ALLOWED_COUNTRY_CODES)


def infer_country_from_host(host: str) -> str:
    host = host.lower().split(":")[0]
    if host.endswith(".edu"):
        return "United States"
    for code, tlds in COUNTRY_TLD_MAP.items():
        if code == "US":
            continue
        for tld in tlds:
            if host.endswith(tld):
                return COUNTRY_NAME_BY_CODE[code]
    return ""


def url_matches_us_or_eu(url: str, allowed_codes: list[str] | None = None) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return False
    if any(host.endswith(bad) for bad in NON_TARGET_TLDS):
        return False
    codes = set(allowed_codes) if allowed_codes else ALLOWED_COUNTRY_CODES
    if "US" in codes and host.endswith(".edu"):
        return True
    for code in codes:
        if code == "US":
            continue
        for tld in COUNTRY_TLD_MAP.get(code, []):
            if host.endswith(tld):
                return True
    # Allow generic .org / .eu research institutions when not in non-target TLDs
    if host.endswith(".eu") and any(c in EU27_CODES for c in codes):
        return True
    return False


def email_matches_target_country(
    email: str,
    allowed_codes: list[str] | None = None,
    allow_verified_org: bool = False,
) -> bool:
    """Strictly verify an email's domain belongs to US or target EU27 countries (never .edu.cn, .ac.uk, etc.)."""
    if not email or "@" not in email:
        return False
    domain = email.strip().lower().split("@", 1)[1]
    if any(domain.endswith(bad) for bad in NON_TARGET_TLDS):
        return False
    if url_matches_us_or_eu("https://" + domain, allowed_codes):
        return True
    if allow_verified_org and domain.endswith(".org"):
        return True
    return False
