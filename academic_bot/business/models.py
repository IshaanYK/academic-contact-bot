from __future__ import annotations

from pydantic import BaseModel, Field

BUSINESS_CATEGORIES: list[str] = [
    "SaaS and Technology",
    "Healthcare",
    "Education",
    "Real Estate",
    "Manufacturing",
    "E-commerce",
    "Finance",
    "Digital Marketing",
    "Startups",
]

COMPANY_SIZES: list[str] = [
    "",
    "1-10",
    "11-50",
    "51-200",
    "201-500",
    "501-1000",
    "1000+",
]


class BusinessSearchRequest(BaseModel):
    industry: str = Field(default="", description="Business category or custom industry")
    subcategory: str = Field(default="", description="Subcategory or niche, e.g. AI, Fintech, Biotech")
    country: str = Field(default="", description="Country filter, e.g. United States, Germany")
    state: str = Field(default="", description="State or region, e.g. California, Bavaria")
    city: str = Field(default="", description="City, e.g. San Francisco, Berlin")
    company_name: str = Field(default="", description="Specific company name or domain")
    company_size: str = Field(default="", description="Employee range e.g. 1-10, 11-50, 51-200")
    job_title: str = Field(default="", description="Target role/designation e.g. Founder, CEO, CTO, VP Sales")
    keywords: str = Field(default="", description="Additional keywords")
    limit: int = Field(default=50, ge=1, le=200)
    only_with_email: bool = Field(default=False)


class BusinessContact(BaseModel):
    full_name: str
    designation: str = ""
    company_name: str = ""
    business_category: str = ""
    business_email: str = ""
    email_status: str = ""
    email_mx_valid: bool | None = None
    email_detail: str = ""
    profile_url: str = ""
    company_website: str = ""
    location: str = ""
    source_url: str = ""
    source_type: str = "company_website"
    confidence: str = "Medium"  # High | Medium | Low
    confidence_score: float = 0.5
