"""
schemas/child.py
Pydantic models for child search criteria, found child reports,
guardian registrations, and candidate results in ShelterAppUiBackend.
"""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class AgeRange(BaseModel):
    exact: int | None = Field(default=None, ge=0, le=18)
    min: int | None = Field(default=None, ge=0, le=18)
    max: int | None = Field(default=None, ge=0, le=18)


class HeightRange(BaseModel):
    min: float | None = Field(default=None, ge=30.0, le=220.0)
    max: float | None = Field(default=None, ge=30.0, le=220.0)


class ChildSearchCriteria(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    age: AgeRange | None = None
    gender: str | None = None
    height_cm: float | None = None
    height_range: HeightRange | None = None
    hair_color: str | None = None
    eye_color: str | None = None
    skin_tone: str | None = None
    clothing: str | list[str] | None = None
    identifying_features: list[str] | None = None
    last_seen_location: str | None = None
    date_missing: str | None = None
    media_id: str | None = None


class SearchChildrenRequest(BaseModel):
    criteria: ChildSearchCriteria
    max_results: int = 50


class Candidate(BaseModel):
    model_config = ConfigDict(extra="allow")

    case_id: str
    age: int | None = None
    gender: str | None = None
    height_cm: float | None = None
    hair_color: str | None = None
    eye_color: str | None = None
    skin_tone: str | None = None
    clothing: str | None = None
    intake_location: str | None = None
    intake_date: str | None = None
    metadata_match_score: float = 0.0
    thumbnail_available: bool = False
    details: dict[str, Any] | None = None


class CandidateSearchResult(BaseModel):
    candidates: list[Candidate] = Field(default_factory=list)
    total_candidates: int = 0
    search_summary: str = ""
    truncated: bool = False


class FoundHeightRange(BaseModel):
    min_cm: float | None = Field(default=None, ge=0.0, le=300.0)
    max_cm: float | None = Field(default=None, ge=0.0, le=300.0)


class FoundChildReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["FoundChildIntakeV1"] = "FoundChildIntakeV1"
    jurisdiction: str | None = None
    submission_id: str | None = None
    received_at: str | None = None
    approx_age: AgeRange = Field(default_factory=AgeRange)
    gender: str | None = None
    height: FoundHeightRange | None = None
    hair_color: str | None = None
    clothing: list[str] = Field(default_factory=list)
    identifying_features: list[str] = Field(default_factory=list)
    found_location: str = Field(min_length=1)
    found_at: str | None = None
    current_circumstances: str | None = None
    authorities_contacted: bool | None = None
    reporter_name: str = Field(min_length=3, max_length=255)
    reporter_contact: str = Field(min_length=7, max_length=64)
    description: str | None = None
    media_reference: str | None = None

    @field_validator("reporter_name")
    @classmethod
    def full_reporter_name(cls, value: str) -> str:
        name = value.strip()
        if len(name.split()) < 2:
            raise ValueError("Provide the finder's full name")
        return name

    @field_validator("reporter_contact")
    @classmethod
    def reporter_phone(cls, value: str) -> str:
        phone = value.strip()
        if not 7 <= sum(char.isdigit() for char in phone) <= 15 or any(
            char not in "+-() .0123456789" for char in phone
        ):
            raise ValueError("Provide a valid contact phone number")
        return phone


class FoundChildSubmissionResult(BaseModel):
    case_reference: str
    submitted_at: str
    guidance: str
    next_steps: list[str] = Field(default_factory=list)
    message: str = ""


class CaseStatusResult(BaseModel):
    case_reference: str
    status: str
    submitted_at: str | None = None
    last_updated_at: str | None = None
    public_message: str
    next_steps: list[str] = Field(default_factory=list)


class ChildRegistrationRequest(BaseModel):
    guardian_name: str
    guardian_phone: str
    guardian_national_id: str | None = None
    child_name: str
    dob: str | None = None
    age: int | None = None
    gender: str | None = None
    hair_color: str | None = None
    eye_color: str | None = None
    skin_tone: str | None = None
    height_cm: float | None = None
    identifying_features: list[str] | None = None
    medical_notes: str | None = None
    emergency_contact: str | None = None
    baseline_photo_media_id: str | None = None


class RegisteredChildSummary(BaseModel):
    id: str
    name: str
    age: int | None = None
    gender: str | None = None
    status: str = "REGISTERED_SAFE"
    registered_at: str


class ChildRegistrationResponse(BaseModel):
    success: bool
    child_id: str
    guardian_id: str
    child_name: str
    status: str = "REGISTERED_SAFE"
    registered_at: str
    message: str
