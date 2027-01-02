from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.contact_identity import normalize_email


class LeadBase(BaseModel):
    company_name: str
    website: str | None = None
    industry: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    contact_title: str | None = None
    company_size: str | None = None
    location: str | None = None
    source: str | None = None


class LeadCreate(LeadBase):
    batch_id: UUID


class LeadEdit(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company_name: str | None = Field(default=None, min_length=1, max_length=255)
    website: str | None = Field(default=None, max_length=255)
    industry: str | None = Field(default=None, max_length=128)
    contact_name: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_title: str | None = Field(default=None, max_length=255)
    company_size: str | None = Field(default=None, max_length=64)
    location: str | None = Field(default=None, max_length=255)
    source: str | None = Field(default=None, max_length=64)
    notes: str | None = Field(default=None, max_length=4000)
    pain_points: str | None = Field(default=None, max_length=2000)
    status: str | None = Field(default=None, max_length=100)

    @field_validator("*")
    @classmethod
    def valid_text(cls, value):
        if value and "\x00" in value:
            raise ValueError("Remove the null character.")
        return value

    @field_validator("company_name")
    @classmethod
    def company_required(cls, value):
        if not value:
            raise ValueError("Company name is required.")
        return value

    @field_validator("contact_email")
    @classmethod
    def validate_email(cls, value):
        return normalize_email(value)


class ManualLead(LeadEdit):
    company_name: str = Field(min_length=1, max_length=255)


class LeadRead(LeadBase):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    batch_id: UUID
    status: str
    archived_at: datetime | None = None
    cleaned_data: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("created_at", "updated_at", "archived_at")
    @classmethod
    def utc_timestamp(cls, value: datetime | None) -> datetime | None:
        # SQLite reloads UTC as naive, PostgreSQL in the session timezone.
        if value is None:
            return None
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)

    # Phase 2 provenance + canonical identity. NULL for every lead created
    # via CSV upload or the demo seed -- only the (future) Phase 3 PDL
    # importer populates these.
    company_identity_id: UUID | None = None
    source_snapshot_id: UUID | None = None
    import_run_id: UUID | None = None
    source_record_id: str | None = None
    source_raw_data: dict[str, Any] | None = None
