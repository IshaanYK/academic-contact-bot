from __future__ import annotations

import csv
import io
from typing import Any
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


def build_csv_bytes(mode: str, results: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    if mode == "business":
        writer.writerow(
            [
                "Full Name",
                "Designation",
                "Company Name",
                "Business Category",
                "Business Email",
                "Email Verification",
                "Profile URL",
                "Company Website",
                "Location",
                "Confidence",
                "Source URL",
            ]
        )
        for r in results:
            writer.writerow(
                [
                    r.get("full_name") or r.get("name") or "",
                    r.get("designation") or "",
                    r.get("company_name") or r.get("organization") or "",
                    r.get("business_category") or r.get("category") or "",
                    r.get("business_email") or r.get("email") or "",
                    r.get("email_detail") or r.get("email_status") or "",
                    r.get("profile_url") or "",
                    r.get("company_website") or r.get("website") or "",
                    r.get("location") or "",
                    r.get("confidence") or "",
                    r.get("source_url") or "",
                ]
            )
    else:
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
        for r in results:
            writer.writerow(
                [
                    r.get("name") or "",
                    r.get("current_role") or "",
                    r.get("role_category") or "",
                    r.get("institution") or "",
                    r.get("country") or "",
                    r.get("research_area") or "",
                    r.get("email") or "",
                    r.get("email_detail") or r.get("email_status") or "",
                    r.get("source_url") or "",
                ]
            )
    return buf.getvalue().encode("utf-8")


def build_excel_bytes(mode: str, results: list[dict[str, Any]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Business Leads" if mode == "business" else "Academic Contacts"

    if mode == "business":
        headers = [
            "Full Name",
            "Designation",
            "Company Name",
            "Business Category",
            "Business Email",
            "Email Verification",
            "Profile URL",
            "Company Website",
            "Location",
            "Confidence",
            "Source URL",
        ]
    else:
        headers = [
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

    ws.append(headers)
    header_fill = PatternFill(start_color="141516", end_color="141516", fill_type="solid")
    header_font = Font(bold=True, color="F7F8F8")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font

    for r in results:
        if mode == "business":
            ws.append(
                [
                    r.get("full_name") or r.get("name") or "",
                    r.get("designation") or "",
                    r.get("company_name") or r.get("organization") or "",
                    r.get("business_category") or r.get("category") or "",
                    r.get("business_email") or r.get("email") or "",
                    r.get("email_detail") or r.get("email_status") or "",
                    r.get("profile_url") or "",
                    r.get("company_website") or r.get("website") or "",
                    r.get("location") or "",
                    r.get("confidence") or "",
                    r.get("source_url") or "",
                ]
            )
        else:
            ws.append(
                [
                    r.get("name") or "",
                    r.get("current_role") or "",
                    r.get("role_category") or "",
                    r.get("institution") or "",
                    r.get("country") or "",
                    r.get("research_area") or "",
                    r.get("email") or "",
                    r.get("email_detail") or r.get("email_status") or "",
                    r.get("source_url") or "",
                ]
            )

    # Set comfortable column widths
    for col in ws.columns:
        col_letter = col[0].column_letter
        max_len = max((len(str(c.value or "")) for c in col), default=12)
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 14), 48)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
