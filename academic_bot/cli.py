from __future__ import annotations

import asyncio
import csv
import json
from pathlib import Path
import socket
import time
import psutil
import typer
from rich.console import Console
from rich.table import Table
import uvicorn

from academic_bot.business.engine import run_business_search
from academic_bot.business.models import BusinessSearchRequest
from academic_bot.business.query_parser import parse_business_query
from academic_bot.engine import run_search
from academic_bot.exports import build_csv_bytes, build_excel_bytes
from academic_bot.models import ALL_ROLES, SearchRequest
from academic_bot.query_parser import parse_natural_query
from academic_bot.verifier import verify_email

cli = typer.Typer(help="ScholarScout — US & EU Academic Researcher & Email Finder Bot")
console = Console()


@cli.command()
def search(
    field: str = typer.Option("", "--field", "-f", help="Research field or topic"),
    country: str = typer.Option("All (US + EU)", "--country", "-c", help="US, EU, or specific country"),
    institution: str = typer.Option("", "--institution", "-i", help="University or research institution"),
    prompt: str = typer.Option("", "--prompt", "-p", help="Natural-language query"),
    only_with_email: bool = typer.Option(False, "--only-email", help="Exclude contacts without public email"),
    max_results: int = typer.Option(200, "--limit", "-n", help="Maximum contacts to return"),
    csv_out: Path | None = typer.Option(None, "--csv", help="Optional CSV output file path"),
    json_out: Path | None = typer.Option(None, "--json", help="Optional JSON output file path"),
) -> None:
    """Search for US & EU PhD students, academic PhD graduates, and research scholars."""
    if prompt.strip():
        req = parse_natural_query(prompt)
        req.only_with_email = only_with_email
        req.max_results = max_results
    else:
        req = SearchRequest(
            research_field=field,
            country=country,
            institution=institution,
            roles=list(ALL_ROLES),
            only_with_email=only_with_email,
            max_results=max_results,
        )

    async def _log(msg: str) -> None:
        console.print(f"[dim]{msg}[/dim]")

    results = asyncio.run(run_search(req, progress_cb=_log))

    table = Table(title=f"Academic Contacts ({len(results)} found, {sum(1 for r in results if r.email)} with email)")
    table.add_column("Name", style="bold white")
    table.add_column("Current Role", style="cyan")
    table.add_column("Institution")
    table.add_column("Research Area")
    table.add_column("Academic Email", style="green")
    table.add_column("Verified")
    table.add_column("Source Page", style="blue")

    for r in results:
        inst_disp = f"{r.institution} ({r.country})" if r.country else r.institution
        v_badge = "MX Valid" if r.email_mx_valid else ("No MX" if r.email else "")
        table.add_row(r.name, r.current_role, inst_disp, r.research_area, r.email, v_badge, r.source_url)

    console.print(table)

    if csv_out:
        with csv_out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                ["Name", "Current Role", "Role Category", "Institution", "Country", "Research Area", "Academic Email", "Email Verification", "Source Page"]
            )
            for r in results:
                writer.writerow(
                    [r.name, r.current_role, r.role_category, r.institution, r.country, r.research_area, r.email, r.email_detail or r.email_status, r.source_url]
                )
        console.print(f"Saved CSV -> {csv_out}")

    if json_out:
        json_out.write_text(json.dumps([r.model_dump() for r in results], indent=2), encoding="utf-8")
        console.print(f"Saved JSON -> {json_out}")


@cli.command()
def verify(
    email: str = typer.Argument(..., help="Email address to verify"),
    smtp: bool = typer.Option(True, "--smtp/--no-smtp", help="Run port-25 SMTP RCPT probe"),
) -> None:
    """Verify whether an email has valid syntax, live MX, SMTP status, and public academic records."""
    res = asyncio.run(verify_email(email, check_smtp=smtp, check_public=True))
    console.print(f"[bold]{res.email}[/bold] -> [cyan]{res.status}[/cyan] ({res.detail})")
    if res.mx_hosts:
        console.print(f"MX hosts: {', '.join(res.mx_hosts[:3])}")
    if res.public_evidence:
        console.print(f"Public records: {', '.join(res.public_evidence)}")


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _free_stale_bot_port(port: int) -> bool:
    """Terminate an existing academic_bot listener on `port` so serve never fails with Errno 10048."""
    terminated = False
    for conn in psutil.net_connections(kind="inet"):
        if conn.laddr and conn.laddr.port == port and conn.status == psutil.CONN_LISTEN and conn.pid:
            try:
                proc = psutil.Process(conn.pid)
                cmdline = " ".join(proc.cmdline()).lower()
                if "academic_bot" in cmdline or "uvicorn" in cmdline:
                    proc.terminate()
                    proc.wait(timeout=3)
                    terminated = True
            except Exception:
                pass
    if terminated:
        time.sleep(0.4)
    return terminated


def _find_available_port(host: str, preferred_port: int) -> int:
    if not _is_port_in_use(host, preferred_port):
        return preferred_port
    _free_stale_bot_port(preferred_port)
    if not _is_port_in_use(host, preferred_port):
        return preferred_port
    for candidate in range(preferred_port + 1, preferred_port + 20):
        if not _is_port_in_use(host, candidate):
            return candidate
    return preferred_port


@cli.command()
def business(
    industry: str = typer.Option("", "--industry", "-i", help="Business category e.g. Startups, SaaS and Technology"),
    subcategory: str = typer.Option("", "--subcategory", "-s", help="Subcategory e.g. AI, Fintech"),
    country: str = typer.Option("", "--country", "-c", help="Country"),
    state: str = typer.Option("", "--state", help="State or region"),
    city: str = typer.Option("", "--city", help="City"),
    company: str = typer.Option("", "--company", help="Company name or domain"),
    title: str = typer.Option("", "--title", "-t", help="Job title e.g. Founder, CEO, CTO"),
    keywords: str = typer.Option("", "--keywords", "-k", help="Keywords"),
    prompt: str = typer.Option("", "--prompt", "-p", help="Natural-language B2B query"),
    only_with_email: bool = typer.Option(False, "--only-email", help="Only include leads with public email"),
    limit: int = typer.Option(50, "--limit", "-n", help="Max leads"),
    csv_out: Path | None = typer.Option(None, "--csv", help="Optional CSV output path"),
    xlsx_out: Path | None = typer.Option(None, "--xlsx", help="Optional Excel output path"),
) -> None:
    """Search for B2B business contacts and founders."""
    if prompt.strip():
        req = parse_business_query(prompt)
        if only_with_email:
            req.only_with_email = True
        req.limit = limit
    else:
        req = BusinessSearchRequest(
            industry=industry,
            subcategory=subcategory,
            country=country,
            state=state,
            city=city,
            company_name=company,
            job_title=title,
            keywords=keywords,
            limit=limit,
            only_with_email=only_with_email,
        )

    async def _log(msg: str) -> None:
        console.print(f"[dim]{msg}[/dim]")

    results = asyncio.run(run_business_search(req, progress_cb=_log))
    table = Table(title=f"Business Leads ({len(results)} found, {sum(1 for r in results if r.business_email)} with email)")
    table.add_column("Full Name", style="bold white")
    table.add_column("Designation", style="cyan")
    table.add_column("Company")
    table.add_column("Business Email", style="green")
    table.add_column("Confidence")
    table.add_column("Location")
    table.add_column("Source URL", style="blue")

    for r in results:
        table.add_row(r.full_name, r.designation, r.company_name, r.business_email, r.confidence, r.location, r.source_url)
    console.print(table)

    dumped = [r.model_dump() for r in results]
    if csv_out:
        csv_out.write_bytes(build_csv_bytes("business", dumped))
        console.print(f"Saved CSV -> {csv_out}")
    if xlsx_out:
        xlsx_out.write_bytes(build_excel_bytes("business", dumped))
        console.print(f"Saved Excel -> {xlsx_out}")


@cli.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
) -> None:
    """Start the ScholarScout web bot UI."""
    chosen_port = _find_available_port(host, port)
    if chosen_port != port:
        console.print(f"[yellow]Port {port} is busy with another app; using port {chosen_port} instead.[/yellow]")
    console.print(f"[cyan]ScholarScout HUD running at http://{host}:{chosen_port}[/cyan]")
    uvicorn.run("academic_bot.app:app", host=host, port=chosen_port, reload=False)


if __name__ == "__main__":
    cli()
