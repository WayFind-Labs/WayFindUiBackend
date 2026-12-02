"""Private, versioned report-only contracts for the two new journeys."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _full_name(value: str) -> str:
    name = value.strip()
    if len(name.split()) < 2:
        raise ValueError("Provide a full name")
    return name


def _phone(value: str) -> str:
    phone = value.strip()
    if not 7 <= sum(char.isdigit() for char in phone) <= 15 or any(
        char not in "+-() .0123456789" for char in phone
    ):
        raise ValueError("Provide a valid contact phone number")
    return phone


class MissingChildReportV1(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["MissingChildReportV1"] = "MissingChildReportV1"
    submission_id: str = Field(min_length=8, max_length=100)
    reporter_name: str = Field(min_length=3, max_length=255)
    reporter_phone: str = Field(min_length=7, max_length=64)
    relationship_to_child: str = Field(min_length=2, max_length=100)
    child_name: str | None = Field(default=None, max_length=255)
    child_description: str | None = Field(default=None, max_length=1000)
    age: int | None = Field(default=None, ge=0, le=18)
    clothing: str | None = Field(default=None, max_length=1000)
    identifying_features: str | None = Field(default=None, max_length=1000)
    last_seen_location: str = Field(min_length=3, max_length=500)
    last_seen_at: datetime | None = None
    last_seen_time_description: str | None = Field(default=None, max_length=255)
    last_seen_time_unknown: bool = False
    confirmation: Literal[True]

    _validate_reporter_name = field_validator("reporter_name")(_full_name)
    _validate_phone = field_validator("reporter_phone")(_phone)

    @model_validator(mode="after")
    def meaningful_child_and_time(self) -> "MissingChildReportV1":
        if not (self.child_name and self.child_name.strip()) and not (
            self.child_description and self.child_description.strip()
        ):
            raise ValueError("Provide the child's name or a description")
        if self.last_seen_at is None and not self.last_seen_time_description and not self.last_seen_time_unknown:
            raise ValueError("Provide the last seen time or mark it unknown")
        if self.last_seen_at is not None and self.last_seen_at.tzinfo is None:
            raise ValueError("Provide the last seen time with a timezone")
        return self


class AdvanceChildRegistrationV1(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["AdvanceChildRegistrationV1"] = "AdvanceChildRegistrationV1"
    submission_id: str = Field(min_length=8, max_length=100)
    guardian_name: str = Field(min_length=3, max_length=255)
    guardian_phone: str = Field(min_length=7, max_length=64)
    child_name: str = Field(min_length=2, max_length=255)
    child_age: int | None = Field(default=None, ge=0, le=18)
    child_date_of_birth: datetime | None = None
    age_unknown: bool = False
    identifying_features: str | None = Field(default=None, max_length=1000)
    confirmation: Literal[True]

    _validate_guardian_name = field_validator("guardian_name")(_full_name)
    _validate_phone = field_validator("guardian_phone")(_phone)

    @model_validator(mode="after")
    def meaningful_child_age(self) -> "AdvanceChildRegistrationV1":
        if self.child_age is None and self.child_date_of_birth is None and not self.age_unknown:
            raise ValueError("Provide age, date of birth, or mark age unknown")
        return self


class IntakeReceipt(BaseModel):
    case_reference: str
    submitted_at: datetime
    status: str
    message: str
