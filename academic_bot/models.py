from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

RoleCategory = Literal[
    "PhD Student",
    "PhD Graduate in Academia",
    "Research Scholar",
]

ALL_ROLES: list[str] = [
    "PhD Student",
    "PhD Graduate in Academia",
    "Research Scholar",
]


class SearchRequest(BaseModel):
    research_field: str = Field(default="", description="Research topic or field")
    country: str = Field(default="All (US + EU)", description="US, EU, or specific country")
    institution: str = Field(default="", description="University or research institution name")
    roles: list[str] = Field(default_factory=lambda: list(ALL_ROLES))
    only_with_email: bool = Field(default=False)
    max_results: int = Field(default=200, ge=1, le=300)


class ResearcherContact(BaseModel):
    name: str
    current_role: str
    role_category: str
    institution: str
    country: str = ""
    research_area: str = ""
    email: str = ""
    email_status: str = ""
    email_mx_valid: bool | None = None
    email_detail: str = ""
    source_url: str
    source_type: str = "university_page"


class ExportRequest(BaseModel):
    results: list[ResearcherContact]
