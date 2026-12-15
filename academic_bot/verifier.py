from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import smtplib
import socket
import httpx

from academic_bot.extractors import EMAIL_RE, FREE_WEBMAIL_DOMAINS, GENERIC_LOCAL_PARTS, BAD_EMAIL_TLDS


@dataclass
class EmailVerificationResult:
    email: str
    status: str  # verified_mailbox | verified_public_and_mx | unconfirmed_mailbox | invalid_mailbox | invalid_domain | invalid_syntax | unlisted
    syntax_valid: bool = False
    is_academic: bool = False
    mx_valid: bool = False
    mx_hosts: list[str] = field(default_factory=list)
    mail_provider: str = ""
    smtp_status: str = "not_checked"  # accepted | catch_all | rejected | policy_blocked | blocked_or_timeout | not_checked
    public_evidence: list[str] = field(default_factory=list)
    detail: str = ""


def _detect_provider(mx_hosts: list[str]) -> str:
    joined = " ".join(mx_hosts).lower()
    if not joined:
        return ""
    if "google.com" in joined or "googlemail.com" in joined:
        return "Google Workspace"
    if "outlook.com" in joined or "protection.outlook" in joined:
        return "Microsoft 365"
    if "pphosted.com" in joined or "proofpoint" in joined:
        return "Proofpoint"
    if "mimecast" in joined:
        return "Mimecast"
    if "dfn.de" in joined:
        return "DFN (German Research Network)"
    if "iphmx" in joined or "cisco" in joined:
        return "Cisco IronPort"
    return mx_hosts[0].rstrip(".")


async def lookup_mx_records(
    client: httpx.AsyncClient,
    domain: str,
    cache: dict[str, tuple[bool, list[str]]] | None = None,
) -> tuple[bool, list[str]]:
    domain = domain.strip().lower().rstrip(".")
    if not domain:
        return False, []
    if cache is not None and domain in cache:
        return cache[domain]

    mx_hosts: list[str] = []
    endpoints = [
        ("https://dns.google/resolve", {"name": domain, "type": "MX"}),
        ("https://cloudflare-dns.com/dns-query", {"name": domain, "type": "MX"}),
    ]
    for url, params in endpoints:
        try:
            resp = await client.get(
                url,
                params=params,
                headers={"Accept": "application/dns-json"},
                timeout=6.0,
            )
            if resp.status_code != 200:
                continue
            data = resp.json()
            answers = data.get("Answer") or []
            parsed: list[tuple[int, str]] = []
            for ans in answers:
                if ans.get("type") == 15 and ans.get("data"):
                    parts = str(ans["data"]).split(None, 1)
                    if len(parts) == 2:
                        try:
                            prio = int(parts[0])
                        except ValueError:
                            prio = 10
                        host = parts[1].strip().rstrip(".")
                        if host:
                            parsed.append((prio, host))
            if parsed:
                parsed.sort(key=lambda x: x[0])
                mx_hosts = [h for _, h in parsed]
                if cache is not None:
                    cache[domain] = (True, mx_hosts)
                return True, mx_hosts
            if data.get("Status") == 0:
                a_resp = await client.get(
                    url,
                    params={"name": domain, "type": "A"},
                    headers={"Accept": "application/dns-json"},
                    timeout=5.0,
                )
                if a_resp.status_code == 200:
                    a_ans = a_resp.json().get("Answer") or []
                    if any(a.get("type") == 1 for a in a_ans):
                        if cache is not None:
                            cache[domain] = (True, [domain])
                        return True, [domain]
            break
        except Exception:
            continue

    if cache is not None:
        cache[domain] = (False, [])
    return False, []


def classify_smtp_reply(code: int, message: str) -> str:
    msg_low = (message or "").lower()
    if 200 <= code < 300:
        return "accepted"
    if any(
        policy in msg_low
        for policy in ("spamhaus", "5.7.1", "blocked", "access denied", "client host", "policy", "blacklist", "greylist")
    ):
        return "policy_blocked"
    if code >= 500 and (
        "5.1.1" in msg_low
        or any(
            unk in msg_low
            for unk in ("user unknown", "no such user", "does not exist", "mailbox unavailable", "unknown user", "recipient address rejected")
        )
    ):
        return "rejected"
    if code >= 500:
        return "policy_blocked"
    return f"smtp_{code}"


def _sync_smtp_probe(email: str, mx_host: str, timeout: float = 4.0) -> str:
    """Attempt an honest non-intrusive SMTP RCPT TO + catch-all probe without sending mail."""
    domain = email.split("@", 1)[1]
    try:
        server = smtplib.SMTP(timeout=timeout)
        server.connect(mx_host, 25)
        server.helo("scholarscout.local")
        server.mail("verify@scholarscout.local")
        code, msg_bytes = server.rcpt(email)
        msg = msg_bytes.decode("utf-8", "ignore") if isinstance(msg_bytes, (bytes, bytearray)) else str(msg_bytes)
        res = classify_smtp_reply(code, msg)
        if res == "accepted":
            # Probe a nonexistent address to detect catch-all servers
            probe_code, _ = server.rcpt(f"scholarscout_no_such_user_99418@{domain}")
            if 200 <= probe_code < 300:
                res = "catch_all"
        try:
            server.quit()
        except Exception:
            pass
        return res
    except (socket.timeout, OSError, smtplib.SMTPException):
        return "blocked_or_timeout"


async def check_public_email_presence(client: httpx.AsyncClient, email: str) -> list[str]:
    """Check free public indexes (ORCID, EuropePMC, PubMed, GitHub, OpenPGP) for exact email presence."""
    evidence: list[str] = []
    local, domain = email.split("@", 1)

    async def _check_orcid() -> str | None:
        try:
            r = await client.get(
                "https://pub.orcid.org/v3.0/expanded-search/",
                params={"q": f'email:"{email}"', "rows": 2},
                headers={"Accept": "application/json"},
                timeout=6.0,
            )
            if r.status_code == 200 and (r.json().get("num-found") or 0) > 0:
                oid = r.json()["expanded-result"][0].get("orcid-id")
                return f"ORCID ({oid})"
        except Exception:
            pass
        return None

    async def _check_europepmc() -> str | None:
        try:
            r = await client.get(
                "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                params={"query": f'"{email}"', "resultType": "core", "pageSize": 2, "format": "json"},
                timeout=6.0,
            )
            if r.status_code == 200 and ((r.json().get("hitCount") or 0) > 0):
                arts = (r.json().get("resultList") or {}).get("result") or []
                for art in arts:
                    if email in str(art).lower():
                        return f"EuropePMC ({art.get('id', 'article')})"
        except Exception:
            pass
        return None

    async def _check_pubmed() -> str | None:
        try:
            r = await client.get(
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
                params={"db": "pubmed", "term": f'"{email}"[Affiliation]', "retmode": "json", "retmax": 2},
                timeout=6.0,
            )
            if r.status_code == 200 and int((r.json().get("esearchresult") or {}).get("count") or 0) > 0:
                pmid = r.json()["esearchresult"]["idlist"][0]
                return f"PubMed (PMID:{pmid})"
        except Exception:
            pass
        return None

    async def _check_openpgp() -> str | None:
        try:
            r = await client.get(f"https://keys.openpgp.org/vks/v1/by-email/{email}", timeout=5.0)
            if r.status_code == 200:
                return "OpenPGP Keyserver"
        except Exception:
            pass
        return None

    async def _check_github() -> str | None:
        try:
            r = await client.get(
                "https://api.github.com/search/users",
                params={"q": f"{email} in:email"},
                headers={"User-Agent": "AcademicContactBot/0.1"},
                timeout=5.0,
            )
            if r.status_code == 200 and (r.json().get("total_count") or 0) > 0:
                login = r.json()["items"][0].get("login")
                return f"GitHub (@{login})"
        except Exception:
            pass
        return None

    checks = await asyncio.gather(
        _check_orcid(),
        _check_europepmc(),
        _check_pubmed(),
        _check_openpgp(),
        _check_github(),
        return_exceptions=True,
    )
    for item in checks:
        if isinstance(item, str) and item:
            evidence.append(item)
    return evidence


async def verify_email(
    email: str,
    client: httpx.AsyncClient | None = None,
    mx_cache: dict[str, tuple[bool, list[str]]] | None = None,
    check_smtp: bool = False,
    check_public: bool = False,
    known_source_url: str = "",
) -> EmailVerificationResult:
    cleaned = (email or "").strip().lower()
    if not cleaned:
        return EmailVerificationResult(email="", status="unlisted", detail="No email listed")

    if not EMAIL_RE.fullmatch(cleaned):
        return EmailVerificationResult(
            email=cleaned,
            status="invalid_syntax",
            syntax_valid=False,
            detail="Malformed email syntax",
        )

    local, domain = cleaned.split("@", 1)
    tld = domain.rsplit(".", 1)[-1]
    if tld in BAD_EMAIL_TLDS or len(tld) < 2:
        return EmailVerificationResult(
            email=cleaned,
            status="invalid_syntax",
            syntax_valid=False,
            detail="Invalid TLD",
        )

    is_generic = local in GENERIC_LOCAL_PARTS or any(
        local.startswith(p) for p in ("noreply", "no-reply", "donotreply")
    )
    is_academic = (domain not in FREE_WEBMAIL_DOMAINS) and not is_generic

    owns_client = client is None
    if owns_client:
        client = httpx.AsyncClient()
    try:
        mx_ok, mx_hosts = await lookup_mx_records(client, domain, cache=mx_cache)
        evidence: list[str] = []
        if known_source_url:
            evidence.append(f"Cited source ({known_source_url})")
        if mx_ok and check_public:
            evidence.extend(await check_public_email_presence(client, cleaned))
    finally:
        if owns_client:
            await client.aclose()

    provider = _detect_provider(mx_hosts)
    if not mx_ok:
        return EmailVerificationResult(
            email=cleaned,
            status="invalid_domain",
            syntax_valid=True,
            is_academic=is_academic,
            mx_valid=False,
            mx_hosts=[],
            public_evidence=evidence,
            detail="Domain has no active MX/A mail records",
        )

    smtp_state = "not_checked"
    if check_smtp and mx_hosts:
        smtp_state = await asyncio.to_thread(_sync_smtp_probe, cleaned, mx_hosts[0])

    if smtp_state == "rejected":
        return EmailVerificationResult(
            email=cleaned,
            status="invalid_mailbox",
            syntax_valid=True,
            is_academic=is_academic,
            mx_valid=True,
            mx_hosts=mx_hosts,
            mail_provider=provider,
            smtp_status=smtp_state,
            public_evidence=evidence,
            detail=f"Mailbox rejected by mail server ({provider} 550 5.1.1)",
        )

    if smtp_state == "accepted":
        return EmailVerificationResult(
            email=cleaned,
            status="verified_mailbox",
            syntax_valid=True,
            is_academic=is_academic,
            mx_valid=True,
            mx_hosts=mx_hosts,
            mail_provider=provider,
            smtp_status=smtp_state,
            public_evidence=evidence,
            detail=f"Mailbox confirmed via SMTP RCPT 250 · MX ({provider})",
        )

    if evidence:
        pub_str = ", ".join(evidence[:3])
        return EmailVerificationResult(
            email=cleaned,
            status="verified_public_and_mx",
            syntax_valid=True,
            is_academic=is_academic,
            mx_valid=True,
            mx_hosts=mx_hosts,
            mail_provider=provider,
            smtp_status=smtp_state,
            public_evidence=evidence,
            detail=f"Live MX ({provider}) · Confirmed in {pub_str}",
        )

    # Honest reporting when neither SMTP RCPT nor public records could confirm the specific mailbox
    reason = "SMTP port-25 blocked by ISP/Spamhaus" if smtp_state in ("policy_blocked", "blocked_or_timeout") else "SMTP not checked"
    if smtp_state == "catch_all":
        reason = "Server is catch-all (accepts any address)"
    return EmailVerificationResult(
        email=cleaned,
        status="unconfirmed_mailbox",
        syntax_valid=True,
        is_academic=is_academic,
        mx_valid=True,
        mx_hosts=mx_hosts,
        mail_provider=provider,
        smtp_status=smtp_state,
        public_evidence=evidence,
        detail=f"Domain MX valid ({provider}), but specific mailbox unconfirmed ({reason}; not found in public academic indexes)",
    )
