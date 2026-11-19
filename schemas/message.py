import json
from typing import Any
from pydantic import BaseModel, ConfigDict, Field, field_validator


class MessageRequest(BaseModel):
    content: str | None = Field(default=None, max_length=2000)
    media_id: str | None = Field(default=None, max_length=128)
    form_data: dict[str, Any] | None = None

    @field_validator("form_data")
    @classmethod
    def bound_form_data(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is not None and len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8")) > 8192:
            raise ValueError("Form data is too large")
        return value


class AgentEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: str
    content: str | None = None
    fields: list[str] | None = None
    results: list[dict[str, Any]] | None = None
    record_id: str | None = None
    submitted_at: str | None = None
    schema_version: str | None = None
    draft_id: str | None = None
    optional_field: str | None = None
    media_id: str | None = None
    case_reference: str | None = None
    confidence_tier: str | None = None
    evidence: dict[str, Any] | None = None
